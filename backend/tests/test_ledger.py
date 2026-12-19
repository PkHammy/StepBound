from datetime import date, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models import StepLedger, User
from app.providers.base import DailySteps
from app.services import ledger as ledger_mod
from app.services.economy import coins_for_total
from app.services.ledger import apply_daily_totals

TODAY = date(2026, 12, 19)


@pytest.fixture()
def user(db) -> User:
    u = User(email="walker@example.com")
    db.add(u)
    db.commit()
    return u


def apply(db, user, totals, provider="mock"):
    return apply_daily_totals(db, user.id, provider,
                              [DailySteps(day=d, steps=s) for d, s in totals], today=TODAY)


def rows(db, user):
    return db.execute(select(StepLedger).where(StepLedger.user_id == user.id)
                      .order_by(StepLedger.provider, StepLedger.bucket_start)).scalars().all()


def test_single_sync_mints_and_records_bucket(db, user):
    r = apply(db, user, [(TODAY, 6001)])
    assert (r.delta_steps, r.coins_awarded, r.buckets_changed, r.coins_balance) == (6001, 3000, 1, 3000)
    [row] = rows(db, user)
    assert row.bucket_start == TODAY and row.bucket_end == TODAY + timedelta(days=1)
    assert (row.raw_steps_total, row.delta_steps_applied, row.coins_awarded) == (6001, 6001, 3000)
    db.refresh(user)
    assert user.coins == 3000


def test_split_syncs_equal_single_sync(db, user):
    # 6001 in three odd pieces: per-sync rounding would lose coins, cumulative math does not.
    awarded = [apply(db, user, [(TODAY, t)]).coins_awarded for t in (1, 3, 6001)]
    assert sum(awarded) == coins_for_total(6001) == 3000
    db.refresh(user)
    assert user.coins == 3000


def test_split_across_soft_cap_equals_single_sync(db, user):
    total = 0
    for t in (14_999, 15_001, 15_003, 21_337):
        total += apply(db, user, [(TODAY, t)]).coins_awarded
    assert total == coins_for_total(21_337)


def test_resync_same_total_does_not_double_mint(db, user):
    apply(db, user, [(TODAY, 10_000)])
    r = apply(db, user, [(TODAY, 10_000)])
    assert (r.delta_steps, r.coins_awarded, r.buckets_changed, r.coins_balance) == (0, 0, 0, 5000)
    [row] = rows(db, user)
    assert row.delta_steps_applied == 10_000


def test_decrease_is_ignored(db, user):
    apply(db, user, [(TODAY, 8000)])
    r = apply(db, user, [(TODAY, 7000)])
    assert r.coins_awarded == 0 and r.delta_steps == 0
    [row] = rows(db, user)
    assert row.raw_steps_total == 8000
    # Growing back past the old high only mints the excess.
    r = apply(db, user, [(TODAY, 9000)])
    assert r.delta_steps == 1000 and r.coins_awarded == 500
    assert r.coins_balance == coins_for_total(9000)


def test_multi_day(db, user):
    days = [TODAY - timedelta(days=i) for i in range(3)]
    r = apply(db, user, [(days[0], 1000), (days[1], 20_000), (days[2], 0)])
    expected = coins_for_total(1000) + coins_for_total(20_000)
    assert r.coins_awarded == expected
    assert r.buckets_changed == 2  # a zero total is not a change
    assert r.delta_steps == 21_000
    # Re-sync of the whole window, one day grew.
    r = apply(db, user, [(days[0], 1500), (days[1], 20_000), (days[2], 0)])
    assert (r.buckets_changed, r.delta_steps, r.coins_awarded) == (1, 500, 250)
    assert r.coins_balance == expected + 250


def test_duplicate_days_in_one_call_take_max(db, user):
    r = apply(db, user, [(TODAY, 3000), (TODAY, 5000), (TODAY, 4000)])
    assert (r.delta_steps, r.coins_awarded, r.buckets_changed) == (5000, 2500, 1)
    assert len(rows(db, user)) == 1


def test_providers_have_separate_buckets(db, user):
    apply(db, user, [(TODAY, 4000)], provider="mock")
    r = apply(db, user, [(TODAY, 4000)], provider="fitbit")
    assert r.coins_awarded == 2000
    assert len(rows(db, user)) == 2


@pytest.mark.parametrize("bad", [[(TODAY, -1)], [(TODAY + timedelta(days=2), 100)]])
def test_rejects_negative_and_future_without_writing(db, user, bad):
    with pytest.raises(ValueError):
        apply(db, user, [(TODAY - timedelta(days=1), 500), *bad])
    assert rows(db, user) == []
    db.refresh(user)
    assert user.coins == 0


def test_tomorrow_utc_is_allowed_for_timezones_ahead_of_utc(db, user):
    r = apply(db, user, [(TODAY + timedelta(days=1), 100)])
    assert r.coins_awarded == 50


def test_unknown_user(db):
    with pytest.raises(LookupError):
        apply_daily_totals(db, 999, "mock", [DailySteps(day=TODAY, steps=1)], today=TODAY)


def test_integrity_error_rolls_back_and_retries_once(db, user, monkeypatch):
    real = ledger_mod._apply_once
    calls = 0

    def flaky(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise IntegrityError("INSERT", {}, Exception("race"))
        return real(*args, **kwargs)

    monkeypatch.setattr(ledger_mod, "_apply_once", flaky)
    r = apply(db, user, [(TODAY, 2000)])
    assert calls == 2 and r.coins_awarded == 1000 and r.coins_balance == 1000


def test_real_insert_race_is_resolved_by_retry(db, user, engine, monkeypatch):
    """Another session inserts the same bucket between our read and our insert."""
    from sqlalchemy.orm import sessionmaker

    real = ledger_mod._apply_once
    calls = 0

    def racing(db_, user_id, provider, merged):
        nonlocal calls
        calls += 1
        if calls == 1:
            other = sessionmaker(bind=engine)()
            other.add(StepLedger(user_id=user_id, provider=provider, bucket_start=TODAY,
                                 bucket_end=TODAY + timedelta(days=1), raw_steps_total=1000,
                                 delta_steps_applied=1000, coins_awarded=500))
            u = other.get(User, user_id)
            u.coins += 500
            other.commit()
            other.close()
            # Simulate our stale read: pretend the bucket did not exist yet.
            orig_execute = db_.execute
            state = {"n": 0}

            def stale_execute(stmt, *a, **kw):
                state["n"] += 1
                result = orig_execute(stmt, *a, **kw)
                if state["n"] == 2:  # the ledger SELECT
                    result.all()
                    return orig_execute(select(StepLedger).where(StepLedger.id == -1))
                return result

            monkeypatch.setattr(db_, "execute", stale_execute)
            try:
                return real(db_, user_id, provider, merged)
            finally:
                monkeypatch.setattr(db_, "execute", orig_execute)
        return real(db_, user_id, provider, merged)

    monkeypatch.setattr(ledger_mod, "_apply_once", racing)
    r = apply(db, user, [(TODAY, 3000)])
    assert calls == 2
    # Only the 2000-step excess over the other session's 1000 is minted.
    assert (r.delta_steps, r.coins_awarded, r.coins_balance) == (2000, 1000, 1500)
    [row] = rows(db, user)
    assert (row.raw_steps_total, row.delta_steps_applied, row.coins_awarded) == (3000, 3000, 1500)
