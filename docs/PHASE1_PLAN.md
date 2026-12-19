# StepBound Phase 1 plan: Auth & Step Economy

Lead: **The Don**. Five crew roles, each owning distinct files so work never collides.

Stack: FastAPI + SQLAlchemy 2 + Alembic + PostgreSQL (tests run on SQLite via `tests/conftest.py`),
React + TypeScript PWA built with Vite.

Shared, Don-owned files (do not rewrite, only read): `backend/app/config.py`, `backend/app/db.py`,
`backend/app/models.py`, `backend/app/main.py`, `backend/tests/conftest.py`.

## Economy rule (blueprint section 3)

Coins are computed from the **cumulative daily total**, never by summing per-sync rounding:

```
coins_for_total(t) = floor(min(t, 15000) * 0.5 + max(t - 15000, 0) * 0.25)
coins awarded on a sync = coins_for_total(new_total) - coins_for_total(old_total)
```

So syncing 6,001 steps in one go or in three pieces gives exactly the same coins.

## Ledger rule (anti-double-mint)

`step_ledger` has `UNIQUE(user_id, provider, bucket_start, bucket_end)` with daily buckets
(`bucket_end = bucket_start + 1 day`). A sync reports each day's **total** from the provider:

* `new_total <= raw_steps_total` → nothing happens (re-sync, or provider revised down).
* otherwise `delta = new_total - raw_steps_total`, coins as above, row and `users.coins` updated
  **in one transaction**, with the user row locked (`SELECT ... FOR UPDATE`) so two concurrent
  syncs can't both mint the same delta. On a unique-constraint race when inserting a new bucket,
  roll back and retry once.
* The service returns the per-sync `delta_steps` so Phase 2 crate charging can hook into the same
  transaction.

## Crew and ownership

| Role | Owns |
| --- | --- |
| **Backend/Economy** | `app/services/economy.py`, `app/services/ledger.py`, `app/api/steps.py`, `app/api/wallet.py`, `alembic.ini`, `alembic/`, `tests/test_economy.py`, `tests/test_ledger.py` |
| **OAuth & Privacy** | `app/api/auth.py`, `app/api/oauth.py`, `app/api/deps.py`, `app/security.py`, `app/providers/*`, `tests/test_auth.py`, `tests/test_oauth.py`, `docs/PRIVACY.md` |
| **Combat Engine** | `app/combat/*`, `tests/test_combat_*.py` (pure Python, no DB; Phase 3 groundwork) |
| **Frontend** | everything under `frontend/` |
| **QA/Tests** | `tests/test_integration_*.py`, `docs/TESTING.md`, review of all of the above |

## Interfaces

### OAuth & Privacy provides

* `app/api/deps.py`: `get_current_user(request, db) -> User` (401 if not logged in).
* App sign-in for Phase 1: `POST /api/auth/dev-login {email}` (only when `ENABLE_MOCK_PROVIDER`
  is true) sets a signed, HttpOnly session cookie; `GET /api/auth/me`; `POST /api/auth/logout`.
* `app/security.py`: `encrypt_token(str) -> str`, `decrypt_token(str) -> str` (Fernet).
* `app/providers/base.py`:
  ```python
  @dataclass(frozen=True)
  class DailySteps:
      day: date
      steps: int  # cumulative total for that provider-local day

  class StepProvider(Protocol):
      name: str
      scopes: list[str]
      def authorize_url(self, state: str, code_verifier: str) -> str: ...
      def exchange_code(self, code: str, code_verifier: str) -> TokenSet: ...
      def refresh(self, refresh_token: str) -> TokenSet: ...
      def revoke(self, token: str) -> None: ...
      def fetch_daily_steps(self, access_token: str, start: date, end: date) -> list[DailySteps]: ...

  def get_provider(name: str) -> StepProvider   # raises KeyError for unknown
  def get_valid_access_token(db, conn: OAuthConnection) -> str  # refreshes + re-encrypts if expired
  ```
* Routes: `GET /api/oauth/connections`, `GET /api/oauth/{provider}/start` (PKCE + state),
  `GET /api/oauth/{provider}/callback`, `DELETE /api/oauth/{provider}` (revoke at provider,
  delete stored tokens), `GET /api/oauth/data-contract` (what is and is never requested).
* `mock` provider: connecting needs no external call; usable only when `ENABLE_MOCK_PROVIDER`.

### Backend/Economy provides

* `app/services/economy.py`: `coins_for_total(total_steps: int) -> int`.
* `app/services/ledger.py`: `apply_daily_totals(db, user_id, provider, totals: list[DailySteps]) -> SyncResult`
  where `SyncResult(delta_steps: int, coins_awarded: int, buckets_changed: int, coins_balance: int)`.
* Routes: `POST /api/steps/sync` (all connected real providers, last 7 days),
  `POST /api/steps/mock-sync {day?: date, total_steps: int}` (mock only),
  `GET /api/steps/ledger?days=14`, `GET /api/me/wallet` → `{coins, scrap, boss_shards}`.

### Frontend consumes

The routes above, through a Vite dev proxy (`/api` → `http://localhost:8000`) so the session cookie
is same-origin.
