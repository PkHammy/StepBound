# Testing StepBound

## Backend (pytest)

All commands run from `backend/` using the project venv (`backend/.venv`).

### SQLite (default, fast)

```powershell
cd backend
.venv\Scripts\python -m pytest -q
```

`tests/conftest.py` points the app at `sqlite+pysqlite:///./test.db` and creates and drops the tables
for every test. It also sets a test-only `TOKEN_ENCRYPTION_KEY` and turns on
`ENABLE_MOCK_PROVIDER`. Environment variables override `backend/.env`, so your real `.env` is never
used for the test database.

The Postgres-only concurrency tests (`tests/test_integration_concurrency.py`) are **skipped** on
SQLite, because SQLite ignores `SELECT ... FOR UPDATE`.

### PostgreSQL (what production runs on, so run this before merging)

You need an empty database the tests can drop and recreate tables in, for example:

```sql
CREATE ROLE stepbound LOGIN PASSWORD 'stepbound';
CREATE DATABASE stepbound_test OWNER stepbound;
```

Then point the suite at it with `STEPBOUND_TEST_DATABASE_URL`:

```powershell
# PowerShell
$env:STEPBOUND_TEST_DATABASE_URL = "postgresql+psycopg://stepbound:stepbound@localhost:5432/stepbound_test"
.venv\Scripts\python -m pytest -q
Remove-Item Env:STEPBOUND_TEST_DATABASE_URL
```

```bash
# Git Bash
STEPBOUND_TEST_DATABASE_URL=postgresql+psycopg://stepbound:stepbound@localhost:5432/stepbound_test \
  .venv/Scripts/python -m pytest -q
```

Never point it at a database you care about: every test drops all tables.

### What the suites cover

| File | Covers |
| --- | --- |
| `test_economy.py`, `test_ledger.py` | Coin formula, soft cap, ledger service (no HTTP) |
| `test_auth.py`, `test_oauth.py` | Session cookie, token encryption, OAuth + PKCE, refresh, disconnect, data contract |
| `test_combat_engine.py` | Pure-Python combat engine |
| `test_integration_flows.py` | End to end over HTTP: dev-login -> mock connect -> mock-sync -> wallet/ledger; re-sync, split syncs across the 15,000 cap, decreases ignored, two users isolated, every protected route returns 401 (no cookie, garbage cookie, tampered cookie), CSRF guards (form-encodable bodies rejected, CORS origin), plus a route inventory that fails when a new route is added so its auth gets reviewed |
| `test_integration_provider_sync.py` | Fitbit (Google Health API) through `POST /api/steps/sync` with Google mocked by `httpx.MockTransport`: minting, idempotent re-sync, sync window (incl. UTC-tomorrow), token refresh, revoked grant -> 409, outages and malformed payloads -> 502, no token in any response, disconnect keeps history and reconnecting doesn't re-mint |
| `test_integration_concurrency.py` | **Postgres only.** Threads with separate sessions apply the same new total for the same user/day at the same time; coins must be minted exactly once (insert and update paths, mixed totals, multi-day window) |

No test makes a real network call. Provider HTTP is mocked by setting
`PROVIDERS["fitbit"].transport` to an `httpx.MockTransport` (see the `google` fixtures).

Useful options: `-k concurrency` to run one area, `-x` to stop at the first failure, `-vv` for full
assertion diffs.

## Frontend

Node is installed at `C:\Program Files\nodejs`. If `npm` is not on your `PATH`, add it first:

```powershell
$env:Path = "C:\Program Files\nodejs;" + $env:Path
```

```powershell
cd frontend
npm install          # first time only
npm run typecheck    # tsc --noEmit
npm run build        # tsc --noEmit && vite build (outputs dist/ with the PWA service worker)
```

There are no frontend unit tests yet; the typecheck is what catches drift between `src/api.ts` and
the backend response shapes, so keep `api.ts` types in sync with the Pydantic response models.

## Before opening a PR

1. Backend on SQLite: all pass (concurrency tests skipped).
2. Backend on Postgres: all pass, none skipped.
3. `npm run build` in `frontend/` succeeds.
