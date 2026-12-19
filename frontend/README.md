# StepBound frontend

A mobile-first React + TypeScript PWA built with Vite. It talks to the FastAPI backend at `/api/*`
through the Vite dev proxy, so the HttpOnly session cookie stays same-origin.

## Run

Requires Node.js 20.19+ or 22.12+ (needed by Vite 7).

```bash
cd frontend
npm install
npm run dev        # http://localhost:5173, proxies /api -> http://localhost:8000
```

Start the backend on port 8000 with `ENABLE_MOCK_PROVIDER=true` so dev sign-in and the mock
provider work.

Other scripts:

* `npm run typecheck` runs `tsc --noEmit`.
* `npm run build` typechecks, then writes the production bundle, service worker and manifest to `dist/`.
* `npm run preview` serves `dist/` on port 4173 with the same `/api` proxy.

Mock tools (the Mock tracker connect button and the "mock sync for today" form) always show in
`npm run dev`. To show them in a production build, set `VITE_ENABLE_MOCK=true` at build time.

## Screens

* **Sign in** (`POST /api/auth/dev-login`): dev email login, no password.
* **Home** (`/`): wallet (coins, scrap, boss shards), a "Sync steps" button, a dev mock-sync form
  (total steps for today), the last sync result (delta steps and coins earned), and the 14-day ledger.
* **Connect** (`/connect`): the static steps-only privacy badge (Step Counts ON;
  Location / GPS NEVER REQUESTED; Heart Rate / Sleep NEVER REQUESTED), Connect buttons for Fitbit
  and Mock, and "Disconnect & Revoke Token". It handles `?status=ok` from the OAuth callback.

## API assumptions for the backend to align with

These come from `docs/PHASE1_PLAN.md`. Where the plan leaves a shape open, the frontend assumes
the following. All types live in `src/api.ts`.

1. **Errors** use the standard FastAPI body, `{"detail": string}` or the validation list
   `{"detail": [{msg, ...}]}`. A `401` from `/api/auth/me` means "not signed in".
2. **`GET /api/auth/me`** returns `{id: int, email: str, created_at?: datetime}`.
   For `POST /api/auth/dev-login {email}`, the frontend ignores the body and re-calls `/me`
   afterwards. Any 2xx status works.
3. **`POST /api/auth/logout`** returns any 2xx status, including 204.
4. **`GET /api/oauth/connections`** returns a JSON **array** of the user's connected providers:
   `[{provider: "fitbit" | "mock", scopes: list[str], last_synced_at: datetime | null, created_at: datetime}]`.
   A provider that isn't in the list counts as not connected. `scopes` can also be the
   space-separated string from the DB column. Tokens must never appear in this response.
5. **`GET /api/oauth/data-contract`** returns `{requested: list[str], never_requested: list[str]}`.
   It only feeds a collapsible "Data contract from the server" section. The privacy badge is
   hard-coded, so it never depends on this call.
6. **`GET /api/oauth/{provider}/start`** is opened as a **full-page navigation**, not fetched.
   It should answer with a `302`:
   * **fitbit:** to Fitbit's consent page. `/callback` then redirects the browser to
     `{FRONTEND_ORIGIN}/connect?status=ok&provider=fitbit`.
   * **mock:** create the connection, then redirect straight to `/connect?status=ok&provider=mock`.
   * **failure:** redirect to `/connect?status=error&provider=...&reason=<short text>`.
     The page also reads `error` if `reason` is absent.

   `FRONTEND_ORIGIN` defaults to `http://localhost:5173`. Cookies are per host, not per port, so
   the session cookie set through the proxy is also sent to `localhost:8000/.../callback`. It
   needs `SameSite=Lax` (not `Strict`) to survive the top-level redirect back from Fitbit.
7. **`DELETE /api/oauth/{provider}`** returns 204 or any 2xx JSON body.
8. **`POST /api/steps/sync`** returns one aggregated `SyncResult`, summed over all connected real
   providers: `{delta_steps, coins_awarded, buckets_changed, coins_balance}`. If nothing is
   connected, return a 4xx with a `detail` message (the UI shows it) or an all-zero result.
9. **`POST /api/steps/mock-sync {day?: "YYYY-MM-DD", total_steps: int}`** returns `SyncResult`.
   The frontend always sends `day` as the user's **local** calendar date. If this requires an
   existing mock connection, say so in the `detail` message.
10. **`GET /api/steps/ledger?days=14`** returns a JSON **array**, newest first, using the
    `step_ledger` column names:
    `[{provider, bucket_start: "YYYY-MM-DD", bucket_end: "YYYY-MM-DD", raw_steps_total, delta_steps_applied, coins_awarded, synced_at}]`.
    The UI keys rows on `provider + bucket_start`.
11. **`GET /api/me/wallet`** returns `{coins, scrap, boss_shards}`, as the plan says.

## Notes

* **PWA:** handled by `vite-plugin-pwa` with `registerType: "autoUpdate"`. The service worker
  never serves `/api/*` navigations from cache, so OAuth redirects always reach the backend.
  The icon is a single SVG (`public/icon.svg`). Some platforms prefer PNG icons, so add
  192/512 PNGs before shipping.
* **Rarity colours** for later phases are CSS variables in `src/styles.css`:
  `--rarity-common` (grey), `--rarity-uncommon` (green), `--rarity-rare` (blue),
  `--rarity-epic` (purple), `--rarity-legendary` (gold). Matching `.rarity-*` classes are included.
