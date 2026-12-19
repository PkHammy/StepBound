"""Anti-double-mint step ledger (see docs/PHASE1_PLAN.md, "Ledger rule").

Providers report each day's *cumulative* total. For every (user, provider, day) bucket we keep the
highest total seen; a sync only mints coins for the increase over that total, and coins are always
computed from cumulative totals (``coins_for_total(new) - coins_for_total(old)``), so split syncs
and re-syncs can never mint more than a single sync of the final total.
"""
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import StepLedger, User
from app.providers.base import DailySteps
from app.services.economy import coins_for_total

# Provider-local days can run up to ~14h ahead of UTC, so "future" means after UTC tomorrow.
_FUTURE_TOLERANCE = timedelta(days=1)
# step_ledger.raw_steps_total is a 32-bit INTEGER; larger values would be a DataError (HTTP 500)
# on Postgres while SQLite silently accepts them.
_MAX_DAILY_STEPS = 2**31 - 1


@dataclass(frozen=True)
class SyncResult:
    delta_steps: int  # steps newly applied by this call (Phase 2 crate charging hooks in here)
    coins_awarded: int
    buckets_changed: int
    coins_balance: int  # users.coins after this call


def utc_today() -> date:
    return datetime.now(timezone.utc).date()


def _normalize(totals: Iterable[DailySteps], today: date) -> dict[date, int]:
    """Validate input and merge duplicate days by taking the max total."""
    latest_allowed = today + _FUTURE_TOLERANCE
    merged: dict[date, int] = {}
    for entry in totals:
        day, steps = entry.day, entry.steps
        if isinstance(day, datetime) or not isinstance(day, date):
            raise ValueError(f"day must be a date, got {day!r}")
        if isinstance(steps, bool) or not isinstance(steps, int):
            raise ValueError(f"steps must be an int, got {steps!r}")
        if steps < 0:
            raise ValueError(f"negative step total for {day.isoformat()}: {steps}")
        if steps > _MAX_DAILY_STEPS:
            raise ValueError(f"step total out of range for {day.isoformat()}: {steps}")
        if day > latest_allowed:
            raise ValueError(f"step total for future day {day.isoformat()}")
        merged[day] = max(steps, merged.get(day, 0))
    return merged


def _apply_once(db: Session, user_id: int, provider: str, merged: dict[date, int]) -> SyncResult:
    # Lock the user row first: concurrent syncs for this user serialize here (Postgres
    # SELECT ... FOR UPDATE; SQLite ignores it but serializes writers anyway).
    user = db.execute(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if user is None:
        raise LookupError(f"user {user_id} not found")

    existing: dict[date, StepLedger] = {}
    if merged:
        rows = db.execute(
            select(StepLedger)
            .where(
                StepLedger.user_id == user_id,
                StepLedger.provider == provider,
                StepLedger.bucket_start.in_(list(merged)),
            )
            .execution_options(populate_existing=True)
        ).scalars()
        existing = {row.bucket_start: row for row in rows}

    delta_total = 0
    coins_total = 0
    changed = 0
    for day in sorted(merged):
        new_total = merged[day]
        row = existing.get(day)
        old_total = row.raw_steps_total if row is not None else 0
        if new_total <= old_total:
            continue  # re-sync or provider revised down: never claw back, never re-mint
        delta = new_total - old_total
        coins = coins_for_total(new_total) - coins_for_total(old_total)
        if row is None:
            row = StepLedger(
                user_id=user_id,
                provider=provider,
                bucket_start=day,
                bucket_end=day + timedelta(days=1),
                raw_steps_total=0,
                delta_steps_applied=0,
                coins_awarded=0,
            )
            db.add(row)
        row.raw_steps_total = new_total
        row.delta_steps_applied += delta
        row.coins_awarded += coins
        delta_total += delta
        coins_total += coins
        changed += 1

    user.coins += coins_total
    db.commit()  # flushes inserts; a unique-constraint race surfaces here as IntegrityError
    return SyncResult(
        delta_steps=delta_total,
        coins_awarded=coins_total,
        buckets_changed=changed,
        coins_balance=user.coins,
    )


def apply_daily_totals(
    db: Session,
    user_id: int,
    provider: str,
    totals: Iterable[DailySteps],
    *,
    today: date | None = None,
) -> SyncResult:
    """Apply provider-reported daily totals to the ledger and the user's wallet in one transaction.

    Raises ValueError for negative totals or future days (nothing is written in that case).
    On a unique-constraint race when inserting a new bucket, rolls back and retries once.
    """
    merged = _normalize(totals, today or utc_today())
    try:
        return _apply_once(db, user_id, provider, merged)
    except IntegrityError:
        db.rollback()
    except BaseException:
        db.rollback()
        raise
    try:
        return _apply_once(db, user_id, provider, merged)
    except BaseException:
        db.rollback()
        raise
