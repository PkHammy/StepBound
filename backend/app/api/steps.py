from datetime import date, datetime, timedelta, timezone

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.api.wallet import WalletOut
from app.config import get_settings
from app.db import get_db
from app.models import OAuthConnection, StepLedger, User
from app.providers.base import ReauthRequired
from app.providers import get_provider, get_valid_access_token
from app.providers.base import DailySteps
from app.services.ledger import SyncResult, apply_daily_totals, utc_today

router = APIRouter()

MOCK_PROVIDER = "mock"
SYNC_WINDOW_DAYS = 7


class SyncResultOut(BaseModel):
    delta_steps: int
    coins_awarded: int
    buckets_changed: int
    coins_balance: int

    @classmethod
    def of(cls, r: SyncResult) -> "SyncResultOut":
        return cls(delta_steps=r.delta_steps, coins_awarded=r.coins_awarded,
                   buckets_changed=r.buckets_changed, coins_balance=r.coins_balance)


class ProviderSyncOut(SyncResultOut):
    provider: str


class SyncResponse(BaseModel):
    result: SyncResultOut  # totals across all providers synced
    providers: list[ProviderSyncOut]
    wallet: WalletOut


class MockSyncIn(BaseModel):
    day: date | None = None  # defaults to today (UTC)
    total_steps: int = Field(ge=0)


class MockSyncResponse(BaseModel):
    result: SyncResultOut
    wallet: WalletOut


class LedgerEntryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    provider: str
    bucket_start: date
    bucket_end: date
    raw_steps_total: int
    delta_steps_applied: int
    coins_awarded: int
    synced_at: datetime


class LedgerResponse(BaseModel):
    entries: list[LedgerEntryOut]


def _wallet(db: Session, user: User) -> WalletOut:
    fresh = db.get(User, user.id, populate_existing=True)
    return WalletOut.model_validate(fresh)


@router.post("/sync", response_model=SyncResponse)
def sync_steps(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> SyncResponse:
    conns = db.execute(
        select(OAuthConnection)
        .where(OAuthConnection.user_id == user.id, OAuthConnection.provider != MOCK_PROVIDER)
        .order_by(OAuthConnection.provider)
    ).scalars().all()

    # Providers bucket by the user's local day, which can be UTC tomorrow for users east of UTC
    # (the ledger allows that, see ledger._FUTURE_TOLERANCE). Without the +1 their "today" would
    # be filtered out of the fetch until UTC midnight.
    start = utc_today() - timedelta(days=SYNC_WINDOW_DAYS - 1)
    end = utc_today() + timedelta(days=1)
    per_provider: list[ProviderSyncOut] = []
    for conn in conns:
        try:
            provider = get_provider(conn.provider)
        except KeyError:
            continue  # connection for a provider this build no longer supports
        try:
            token = get_valid_access_token(db, conn)
            totals = provider.fetch_daily_steps(token, start, end)
        except ReauthRequired as exc:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                f"{conn.provider}: please reconnect your tracker") from exc
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            # KeyError/TypeError/ValueError: malformed provider payload -> 502, not a 500.
            raise HTTPException(status.HTTP_502_BAD_GATEWAY,
                                f"{conn.provider}: step fetch failed") from exc
        try:
            r = apply_daily_totals(db, user.id, conn.provider, totals)
        except ValueError as exc:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY,
                                f"{conn.provider}: invalid step data ({exc})") from exc
        conn.last_synced_at = datetime.now(timezone.utc)
        db.commit()
        per_provider.append(ProviderSyncOut(provider=conn.provider, **SyncResultOut.of(r).model_dump()))

    wallet = _wallet(db, user)
    total = SyncResultOut(
        delta_steps=sum(p.delta_steps for p in per_provider),
        coins_awarded=sum(p.coins_awarded for p in per_provider),
        buckets_changed=sum(p.buckets_changed for p in per_provider),
        coins_balance=wallet.coins,
    )
    return SyncResponse(result=total, providers=per_provider, wallet=wallet)


@router.post("/mock-sync", response_model=MockSyncResponse)
def mock_sync(body: MockSyncIn, user: User = Depends(get_current_user),
              db: Session = Depends(get_db)) -> MockSyncResponse:
    if not get_settings().enable_mock_provider:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    day = body.day or utc_today()
    try:
        r = apply_daily_totals(db, user.id, MOCK_PROVIDER, [DailySteps(day=day, steps=body.total_steps)])
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return MockSyncResponse(result=SyncResultOut.of(r), wallet=_wallet(db, user))


@router.get("/ledger", response_model=LedgerResponse)
def get_ledger(days: int = Query(14, ge=1, le=90), user: User = Depends(get_current_user),
               db: Session = Depends(get_db)) -> LedgerResponse:
    since = utc_today() - timedelta(days=days - 1)
    rows = db.execute(
        select(StepLedger)
        .where(StepLedger.user_id == user.id, StepLedger.bucket_start >= since)
        .order_by(StepLedger.bucket_start.desc(), StepLedger.provider)
    ).scalars().all()
    return LedgerResponse(entries=[LedgerEntryOut.model_validate(r) for r in rows])
