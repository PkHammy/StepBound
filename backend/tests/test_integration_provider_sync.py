"""Fitbit (Google Health API) end to end through /api/steps/sync, with Google's HTTP mocked by
httpx.MockTransport (same technique as tests/test_oauth.py). No real network is used."""
import json
from datetime import date, datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.models import OAuthConnection, StepLedger
from app.providers import PROVIDERS
from app.providers.fitbit import DAILY_STEPS_URL, REVOKE_URL, STEPS_SCOPE, TOKEN_URL
from app.services.economy import coins_for_total
from app.services.ledger import utc_today

ACCESS = "ya29.integration-access-SECRET"
REFRESH = "1//integration-refresh-SECRET"
TODAY = utc_today()


def _civil_date(obj: dict) -> date:
    d = obj["date"]
    return date(d["year"], d["month"], d["day"])


class FakeGoogle:
    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.challenge: str | None = None
        self.steps: dict[date, int] = {}
        self.steps_status = 200
        self.steps_payload: dict | None = None  # overrides the generated payload
        self.refresh_status = 200
        self.refresh_count = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if url == TOKEN_URL:
            form = parse_qs(request.content.decode())
            if form["grant_type"] == ["authorization_code"]:
                from app.security import code_challenge_s256
                assert code_challenge_s256(form["code_verifier"][0]) == self.challenge
                return httpx.Response(200, json={
                    "access_token": ACCESS, "refresh_token": REFRESH, "expires_in": 3599,
                    "scope": STEPS_SCOPE, "token_type": "Bearer"})
            if self.refresh_status != 200:
                return httpx.Response(self.refresh_status, json={"error": "invalid_grant"})
            self.refresh_count += 1
            return httpx.Response(200, json={
                "access_token": f"ya29.refreshed-{self.refresh_count}-SECRET",
                "expires_in": 3599, "scope": STEPS_SCOPE})
        if url == REVOKE_URL:
            return httpx.Response(200, json={})
        if url == DAILY_STEPS_URL:
            if self.steps_status != 200:
                return httpx.Response(self.steps_status, json={"error": {"code": self.steps_status}})
            if self.steps_payload is not None:
                return httpx.Response(200, json=self.steps_payload)
            body = json.loads(request.content)
            start = _civil_date(body["range"]["start"])
            end = _civil_date(body["range"]["end"])  # exclusive
            points = []
            d = start
            while d < end:
                if d in self.steps:
                    civil = {"date": {"year": d.year, "month": d.month, "day": d.day}, "time": {}}
                    points.append({"civilStartTime": civil, "civilEndTime": civil,
                                   "steps": {"countSum": str(self.steps[d])}})
                d += timedelta(days=1)
            return httpx.Response(200, json={"rollupDataPoints": points})
        return httpx.Response(404)

    def step_calls(self) -> list[httpx.Request]:
        return [r for r in self.requests if str(r.url) == DAILY_STEPS_URL]


@pytest.fixture()
def google(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "fitbit_client_id", "test-client")
    monkeypatch.setattr(s, "fitbit_client_secret", "test-secret")
    fake = FakeGoogle()
    monkeypatch.setattr(PROVIDERS["fitbit"], "transport", httpx.MockTransport(fake.handler))
    return fake


def connect_fitbit(client, google):
    r = client.get("/api/oauth/fitbit/start")
    assert r.status_code == 200, r.text
    q = parse_qs(urlparse(r.json()["authorize_url"]).query)
    google.challenge = q["code_challenge"][0]
    r = client.get("/api/oauth/fitbit/callback",
                   params={"state": q["state"][0], "code": "good-code"}, follow_redirects=False)
    assert r.status_code == 302 and "status=ok" in r.headers["location"], r.headers
    return r


def sync(client, expect=200):
    r = client.post("/api/steps/sync")
    assert r.status_code == expect, r.text
    return r.json()


def _conn(db) -> OAuthConnection | None:
    db.expire_all()
    return db.execute(select(OAuthConnection).where(OAuthConnection.provider == "fitbit")
                      ).scalar_one_or_none()


# --- happy path ---------------------------------------------------------------------------------

def test_fitbit_sync_mints_from_daily_totals_and_resync_is_idempotent(logged_in, google, db):
    connect_fitbit(logged_in, google)
    y = TODAY - timedelta(days=1)
    google.steps = {y: 20_000, TODAY: 3001}

    body = sync(logged_in)
    expected = coins_for_total(20_000) + coins_for_total(3001)
    assert body["result"] == {"delta_steps": 23_001, "coins_awarded": expected,
                              "buckets_changed": 2, "coins_balance": expected}
    assert body["providers"] == [{"provider": "fitbit", **body["result"]}]
    assert body["wallet"]["coins"] == expected

    # Same totals again: nothing minted.
    body = sync(logged_in)
    assert body["result"]["coins_awarded"] == 0 and body["result"]["buckets_changed"] == 0
    assert logged_in.get("/api/me/wallet").json()["coins"] == expected

    # Today grows, yesterday is revised down: only today's excess mints, yesterday is kept.
    google.steps = {y: 19_000, TODAY: 9001}
    body = sync(logged_in)
    assert body["result"]["delta_steps"] == 6000 and body["result"]["coins_awarded"] == 3000
    entries = {e["bucket_start"]: e for e in logged_in.get("/api/steps/ledger").json()["entries"]}
    assert entries[y.isoformat()]["raw_steps_total"] == 20_000
    assert entries[TODAY.isoformat()]["raw_steps_total"] == 9001
    assert all(e["provider"] == "fitbit" for e in entries.values())

    conns = logged_in.get("/api/oauth/connections").json()["connections"]
    assert next(c for c in conns if c["provider"] == "fitbit")["last_synced_at"] is not None


def test_fitbit_sync_window_covers_last_7_days_and_utc_tomorrow(logged_in, google):
    """Users east of UTC are already on UTC-tomorrow; their 'today' must be fetched too."""
    connect_fitbit(logged_in, google)
    tomorrow = TODAY + timedelta(days=1)
    google.steps = {tomorrow: 1000, TODAY - timedelta(days=6): 2000,
                    TODAY - timedelta(days=7): 4000}  # day 8 back: outside the window
    body = sync(logged_in)
    assert body["result"]["delta_steps"] == 3000
    [call] = google.step_calls()
    rng = json.loads(call.content)["range"]
    assert _civil_date(rng["start"]) == TODAY - timedelta(days=6)
    assert _civil_date(rng["end"]) == TODAY + timedelta(days=2)  # exclusive


def test_split_provider_syncs_across_cap_equal_one_sync(logged_in, google):
    connect_fitbit(logged_in, google)
    total = 0
    for t in (7_777, 14_999, 15_000, 15_001, 25_555):
        google.steps = {TODAY: t}
        total += sync(logged_in)["result"]["coins_awarded"]
    assert total == coins_for_total(25_555)


def test_fitbit_and_mock_buckets_are_independent(logged_in, google):
    connect_fitbit(logged_in, google)
    logged_in.get("/api/oauth/mock/start")
    logged_in.post("/api/steps/mock-sync", json={"total_steps": 4000})
    google.steps = {TODAY: 4000}
    body = sync(logged_in)
    # /sync only covers real providers; the mock connection is not fetched.
    assert [p["provider"] for p in body["providers"]] == ["fitbit"]
    assert body["result"]["coins_awarded"] == 2000
    assert body["wallet"]["coins"] == 4000


def test_sync_with_no_connections_is_a_no_op(logged_in):
    body = sync(logged_in)
    assert body["providers"] == []
    assert body["result"] == {"delta_steps": 0, "coins_awarded": 0, "buckets_changed": 0,
                              "coins_balance": 0}


def test_expired_token_is_refreshed_during_sync(logged_in, google, db):
    connect_fitbit(logged_in, google)
    conn = _conn(db)
    conn.token_expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()
    google.steps = {TODAY: 1000}
    sync(logged_in)
    assert google.refresh_count == 1
    assert google.step_calls()[-1].headers["authorization"] == "Bearer ya29.refreshed-1-SECRET"


# --- failures -----------------------------------------------------------------------------------

def test_revoked_grant_returns_409_and_mints_nothing(logged_in, google, db):
    connect_fitbit(logged_in, google)
    conn = _conn(db)
    conn.token_expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()
    google.refresh_status = 400  # invalid_grant -> ReauthRequired
    google.steps = {TODAY: 5000}
    body = sync(logged_in, expect=409)
    assert "reconnect" in body["detail"]
    assert google.step_calls() == []
    assert logged_in.get("/api/me/wallet").json()["coins"] == 0


def test_access_token_rejected_by_api_returns_409(logged_in, google):
    connect_fitbit(logged_in, google)
    google.steps_status = 401
    assert "reconnect" in sync(logged_in, expect=409)["detail"]


@pytest.mark.parametrize("status_code", [500, 503, 429])
def test_provider_outage_returns_502(logged_in, google, status_code):
    connect_fitbit(logged_in, google)
    google.steps_status = status_code
    sync(logged_in, expect=502)
    assert logged_in.get("/api/me/wallet").json()["coins"] == 0


@pytest.mark.parametrize("payload", [
    {"rollupDataPoints": [{"steps": {"countSum": "10"}}]},  # no civilStartTime
    {"rollupDataPoints": [{"civilStartTime": {"date": {"year": 2026, "month": 13, "day": 1}},
                           "steps": {"countSum": "10"}}]},  # invalid date
    {"rollupDataPoints": [{"civilStartTime": {"date": {"year": 2026, "month": 1, "day": 1}},
                           "steps": {"countSum": "ten"}}]},  # non-numeric count
])
def test_malformed_provider_payload_returns_502_not_500(logged_in, google, payload):
    connect_fitbit(logged_in, google)
    google.steps_payload = payload
    sync(logged_in, expect=502)
    assert logged_in.get("/api/me/wallet").json()["coins"] == 0


def test_negative_provider_total_returns_502_and_writes_nothing(logged_in, google, db):
    connect_fitbit(logged_in, google)
    google.steps = {TODAY - timedelta(days=1): 3000, TODAY: -5}
    sync(logged_in, expect=502)
    assert db.execute(select(StepLedger)).scalars().all() == []


# --- tokens never leave the server --------------------------------------------------------------

def test_tokens_never_appear_in_any_json_response(logged_in, google, db):
    responses = [connect_fitbit(logged_in, google)]
    conn = _conn(db)
    secrets = [ACCESS, REFRESH, conn.encrypted_access_token, conn.encrypted_refresh_token,
               "SECRET"]
    google.steps = {TODAY: 4321}
    responses.append(logged_in.post("/api/steps/sync"))
    # Force a refresh so the refreshed token is also checked.
    conn.token_expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()
    google.steps = {TODAY: 5321}
    responses.append(logged_in.post("/api/steps/sync"))
    for path in ("/api/auth/me", "/api/oauth/connections", "/api/oauth/data-contract",
                 "/api/steps/ledger", "/api/me/wallet", "/api/oauth/fitbit/start",
                 "/openapi.json"):
        responses.append(logged_in.get(path))
    responses.append(logged_in.post("/api/steps/mock-sync", json={"total_steps": 1}))
    google.steps_status = 401
    responses.append(logged_in.post("/api/steps/sync"))  # error bodies too
    google.steps_status = 500
    responses.append(logged_in.post("/api/steps/sync"))
    responses.append(logged_in.delete("/api/oauth/fitbit"))

    assert len(responses) == 14
    for r in responses:
        text = r.text + str(dict(r.headers))
        for s in secrets:
            assert s not in text, (r.request.method, r.request.url, s)


# --- disconnect ---------------------------------------------------------------------------------

def test_disconnect_keeps_ledger_and_coins_and_reconnect_does_not_remint(logged_in, google, db):
    connect_fitbit(logged_in, google)
    google.steps = {TODAY: 12_000}
    minted = sync(logged_in)["result"]["coins_awarded"]
    assert minted == 6000

    r = logged_in.delete("/api/oauth/fitbit")
    assert r.status_code == 200 and r.json()["revoked_at_provider"] is True
    assert _conn(db) is None
    assert logged_in.get("/api/me/wallet").json()["coins"] == 6000
    [entry] = logged_in.get("/api/steps/ledger").json()["entries"]
    assert entry["provider"] == "fitbit" and entry["raw_steps_total"] == 12_000

    # With no connection, /sync does not touch the old bucket.
    assert sync(logged_in)["providers"] == []

    # Reconnecting and re-syncing the same day must not mint the same steps again.
    connect_fitbit(logged_in, google)
    body = sync(logged_in)
    assert body["result"]["coins_awarded"] == 0
    assert body["wallet"]["coins"] == 6000


def test_mock_disconnect_keeps_ledger(logged_in):
    logged_in.get("/api/oauth/mock/start")
    logged_in.post("/api/steps/mock-sync", json={"total_steps": 2000})
    assert logged_in.delete("/api/oauth/mock").status_code == 200
    assert logged_in.get("/api/me/wallet").json()["coins"] == 1000
    assert len(logged_in.get("/api/steps/ledger").json()["entries"]) == 1
