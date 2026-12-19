"""Fitbit step counts, via the Google Health API.

The legacy Fitbit Web API (api.fitbit.com, www.fitbit.com/oauth2/authorize) lost support on
2026-09-30 and was turned off on 2026-11-02 (requests return HTTP 410 Gone). Fitbit data is now
read through the Google Health API with Google OAuth 2.0:
https://developers.google.com/health/about

The provider key stays "fitbit" because that is what users recognise and what the rest of the app
uses. ``FITBIT_CLIENT_ID`` / ``FITBIT_CLIENT_SECRET`` must be a *Google Cloud* OAuth web client with
the Google Health API enabled.

Privacy: Google has no steps-only scope. Steps are covered by
``googlehealth.activity_and_fitness.readonly``, the narrowest scope that includes them. We request
that one scope and nothing else, and only ever call the steps ``dailyRollUp`` endpoint.
"""
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx

from app.config import get_settings
from app.providers.base import DailySteps, ReauthRequired, TokenSet
from app.security import code_challenge_s256

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API_BASE = "https://health.googleapis.com/v4"
DAILY_STEPS_URL = API_BASE + "/users/me/dataTypes/steps/dataPoints:dailyRollUp"

STEPS_SCOPE = "https://www.googleapis.com/auth/googlehealth.activity_and_fitness.readonly"
MAX_RANGE_DAYS = 90  # dailyRollUp limit for steps
TIMEOUT = httpx.Timeout(15.0)


class ProviderNotConfigured(RuntimeError):
    pass


def _civil(d: date) -> dict:
    return {"date": {"year": d.year, "month": d.month, "day": d.day},
            "time": {"hours": 0, "minutes": 0, "seconds": 0, "nanos": 0}}


def _parse_civil_date(obj: dict) -> date:
    d = obj["date"]
    return date(int(d["year"]), int(d["month"]), int(d["day"]))


def _json_error(r: httpx.Response) -> str | None:
    try:
        body = r.json()
    except ValueError:
        return None
    return body.get("error") if isinstance(body, dict) else None


class FitbitProvider:
    name = "fitbit"
    display_name = "Fitbit (via Google Health API)"
    scopes = [STEPS_SCOPE]

    def __init__(self) -> None:
        # Tests swap this for httpx.MockTransport; None means real network.
        self.transport: httpx.BaseTransport | None = None

    # -- helpers --------------------------------------------------------------------------------
    def _client(self) -> httpx.Client:
        return httpx.Client(transport=self.transport, timeout=TIMEOUT)

    @staticmethod
    def _creds() -> tuple[str, str, str]:
        s = get_settings()
        if not s.fitbit_client_id or not s.fitbit_client_secret:
            raise ProviderNotConfigured(
                "fitbit is not configured: set FITBIT_CLIENT_ID and FITBIT_CLIENT_SECRET "
                "(a Google Cloud OAuth client with the Google Health API enabled)")
        return s.fitbit_client_id, s.fitbit_client_secret, s.fitbit_redirect_uri

    @staticmethod
    def _token_set(payload: dict, fallback_refresh: str | None = None) -> TokenSet:
        expires_in = payload.get("expires_in")
        expires_at = (datetime.now(timezone.utc) + timedelta(seconds=int(expires_in))
                      if expires_in is not None else None)
        scope = payload.get("scope") or ""
        return TokenSet(
            access_token=payload["access_token"],
            # Google omits refresh_token on refresh responses: keep the one we have.
            refresh_token=payload.get("refresh_token") or fallback_refresh,
            expires_at=expires_at,
            scopes=scope.split(),
        )

    def _token_request(self, data: dict, fallback_refresh: str | None = None) -> TokenSet:
        client_id, client_secret, _ = self._creds()
        with self._client() as c:
            r = c.post(TOKEN_URL, data={**data, "client_id": client_id,
                                        "client_secret": client_secret})
        if r.status_code == 400 and _json_error(r) == "invalid_grant":
            raise ReauthRequired("fitbit grant is no longer valid; reconnect required")
        r.raise_for_status()
        return self._token_set(r.json(), fallback_refresh)

    # -- StepProvider ---------------------------------------------------------------------------
    def authorize_url(self, state: str, code_verifier: str) -> str:
        client_id, _, redirect_uri = self._creds()
        params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(self.scopes),
            "state": state,
            "code_challenge": code_challenge_s256(code_verifier),
            "code_challenge_method": "S256",
            "access_type": "offline",  # we need a refresh token for background syncs
            "prompt": "consent",  # guarantees a refresh token on reconnect
            # include_granted_scopes deliberately NOT set: never inherit broader old grants.
        }
        return AUTHORIZE_URL + "?" + urlencode(params)

    def exchange_code(self, code: str, code_verifier: str) -> TokenSet:
        _, _, redirect_uri = self._creds()
        return self._token_request({"grant_type": "authorization_code", "code": code,
                                    "code_verifier": code_verifier,
                                    "redirect_uri": redirect_uri})

    def refresh(self, refresh_token: str) -> TokenSet:
        return self._token_request({"grant_type": "refresh_token",
                                    "refresh_token": refresh_token},
                                   fallback_refresh=refresh_token)

    def revoke(self, token: str) -> None:
        # Revoking either token revokes the whole grant at Google.
        with self._client() as c:
            r = c.post(REVOKE_URL, data={"token": token})
        # 400 invalid_token means it is already revoked/expired: that's the outcome we want.
        if r.status_code != 400:
            r.raise_for_status()

    def fetch_daily_steps(self, access_token: str, start: date, end: date) -> list[DailySteps]:
        """Daily step totals for ``start``..``end`` inclusive, in the user's local (civil) days."""
        if end < start:
            return []
        if (end - start).days + 1 > MAX_RANGE_DAYS:
            raise ValueError(f"range larger than {MAX_RANGE_DAYS} days")
        body: dict = {
            "range": {"start": _civil(start), "end": _civil(end + timedelta(days=1))},
            "windowSizeDays": 1,
            "pageSize": MAX_RANGE_DAYS,
        }
        out: dict[date, int] = {}
        with self._client() as c:
            while True:
                r = c.post(DAILY_STEPS_URL, json=body,
                           headers={"Authorization": f"Bearer {access_token}"})
                if r.status_code == 401:
                    raise ReauthRequired("fitbit access token rejected")
                r.raise_for_status()
                payload = r.json()
                for point in payload.get("rollupDataPoints", []):
                    day = _parse_civil_date(point["civilStartTime"])
                    steps = point.get("steps") or {}
                    # countSum is an int64, serialised as a JSON string.
                    out[day] = int(steps.get("countSum", 0) or 0)
                token = payload.get("nextPageToken")
                if not token:
                    break
                body = {**body, "pageToken": token}
        return [DailySteps(day=d, steps=s) for d, s in sorted(out.items()) if start <= d <= end]
