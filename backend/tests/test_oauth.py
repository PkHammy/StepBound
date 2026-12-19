"""OAuth + privacy tests. All provider HTTP goes through httpx.MockTransport: no real network."""
import json
from datetime import date, datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.models import OAuthConnection, StepLedger, User
from app.providers import PROVIDERS, get_valid_access_token
from app.providers.base import DailySteps, ReauthRequired
from app.providers.fitbit import (DAILY_STEPS_URL, REVOKE_URL, STEPS_SCOPE, TOKEN_URL)
from app.security import code_challenge_s256, decrypt_token, encrypt_token

ACCESS = "ya29.plaintext-access-token"
REFRESH = "1//plaintext-refresh-token"


class FakeGoogle:
    """Records requests and answers like Google's OAuth + Health endpoints."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.expected_challenge: str | None = None
        self.granted_scope = STEPS_SCOPE
        self.revoke_status = 200
        self.refresh_count = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if url == TOKEN_URL:
            form = parse_qs(request.content.decode())
            grant = form["grant_type"][0]
            assert form["client_id"] == ["test-client"]
            assert form["client_secret"] == ["test-secret"]
            if grant == "authorization_code":
                assert form["code"] == ["good-code"]
                verifier = form["code_verifier"][0]
                if code_challenge_s256(verifier) != self.expected_challenge:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                return httpx.Response(200, json={
                    "access_token": ACCESS, "refresh_token": REFRESH, "expires_in": 3599,
                    "scope": self.granted_scope, "token_type": "Bearer"})
            if grant == "refresh_token":
                if form["refresh_token"] != [REFRESH]:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                self.refresh_count += 1
                # Google does not return a new refresh token on refresh.
                return httpx.Response(200, json={
                    "access_token": f"ya29.refreshed-{self.refresh_count}", "expires_in": 3599,
                    "scope": STEPS_SCOPE, "token_type": "Bearer"})
        if url == REVOKE_URL:
            return httpx.Response(self.revoke_status, json={})
        if url == DAILY_STEPS_URL:
            body = json.loads(request.content)
            if "pageToken" not in body:
                return httpx.Response(200, json={"rollupDataPoints": [
                    _point(date(2026, 12, 17), "8430")], "nextPageToken": "p2"})
            return httpx.Response(200, json={"rollupDataPoints": [
                _point(date(2026, 12, 18), "11245"), _point(date(2026, 12, 19), None)]})
        return httpx.Response(404)


def _point(d: date, count: str | None) -> dict:
    p = {"civilStartTime": {"date": {"year": d.year, "month": d.month, "day": d.day}, "time": {}},
         "civilEndTime": {"date": {"year": d.year, "month": d.month, "day": d.day},
                          "time": {"hours": 23, "minutes": 59, "seconds": 59}}}
    if count is not None:
        p["steps"] = {"countSum": count}
    return p


@pytest.fixture()
def google(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "fitbit_client_id", "test-client")
    monkeypatch.setattr(s, "fitbit_client_secret", "test-secret")
    fake = FakeGoogle()
    monkeypatch.setattr(PROVIDERS["fitbit"], "transport", httpx.MockTransport(fake.handler))
    return fake


def _user(db) -> User:
    db.expire_all()
    return db.execute(select(User).where(User.email == "test@example.com")).scalar_one()


def _conn(db, provider="fitbit") -> OAuthConnection | None:
    db.expire_all()
    return db.execute(select(OAuthConnection).where(OAuthConnection.provider == provider)
                      ).scalar_one_or_none()


def _start(client, google) -> dict:
    r = client.get("/api/oauth/fitbit/start")
    assert r.status_code == 200, r.text
    url = r.json()["authorize_url"]
    q = parse_qs(urlparse(url).query)
    google.expected_challenge = q["code_challenge"][0]
    return q


def _connect(client, google):
    q = _start(client, google)
    return client.get("/api/oauth/fitbit/callback",
                      params={"state": q["state"][0], "code": "good-code"},
                      follow_redirects=False)


# --- start --------------------------------------------------------------------------------------

def test_start_requires_login(client):
    assert client.get("/api/oauth/fitbit/start").status_code == 401


def test_start_builds_pkce_url_with_steps_scope_only(logged_in, google, db):
    r = logged_in.get("/api/oauth/fitbit/start")
    assert r.status_code == 200
    url = urlparse(r.json()["authorize_url"])
    q = parse_qs(url.query)
    assert url.netloc == "accounts.google.com"
    assert q["scope"] == [STEPS_SCOPE]
    assert "location" not in q["scope"][0] and "sleep" not in q["scope"][0]
    assert q["code_challenge_method"] == ["S256"]
    assert q["access_type"] == ["offline"]
    assert "include_granted_scopes" not in q
    assert len(q["state"][0]) >= 32
    # state + verifier only in a signed short-lived cookie, never in the DB
    cookie = r.headers["set-cookie"].lower()
    assert "sb_oauth_fitbit=" in cookie and "httponly" in cookie and "max-age=600" in cookie
    assert q["state"][0] not in r.headers["set-cookie"]  # signed payload, not raw
    assert _conn(db) is None


def test_start_redirect_mode(logged_in, google):
    r = logged_in.get("/api/oauth/fitbit/start", params={"redirect": "true"},
                      follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"].startswith("https://accounts.google.com/o/oauth2/v2/auth?")


def test_start_unconfigured_fitbit_is_503(logged_in, monkeypatch):
    monkeypatch.setattr(get_settings(), "fitbit_client_id", "")
    assert logged_in.get("/api/oauth/fitbit/start").status_code == 503


def test_unknown_provider_404(logged_in):
    assert logged_in.get("/api/oauth/strava/start").status_code == 404


# --- callback -----------------------------------------------------------------------------------

def test_callback_stores_encrypted_tokens_and_redirects(logged_in, google, db):
    r = _connect(logged_in, google)
    assert r.status_code == 302
    assert r.headers["location"] == "http://localhost:5173/connect?status=ok&provider=fitbit"

    conn = _conn(db)
    assert conn is not None and conn.user_id == _user(db).id
    assert conn.encrypted_access_token != ACCESS and ACCESS not in conn.encrypted_access_token
    assert decrypt_token(conn.encrypted_access_token) == ACCESS
    assert decrypt_token(conn.encrypted_refresh_token) == REFRESH
    assert conn.scopes == STEPS_SCOPE
    assert conn.token_expires_at is not None


def test_tokens_never_in_responses(logged_in, google, db):
    _connect(logged_in, google)
    conn = _conn(db)
    for path in ("/api/oauth/connections", "/api/oauth/data-contract", "/api/auth/me"):
        body = logged_in.get(path).text
        for secret in (ACCESS, REFRESH, conn.encrypted_access_token,
                       conn.encrypted_refresh_token):
            assert secret not in body, path
    conns = logged_in.get("/api/oauth/connections").json()["connections"]
    fitbit = next(c for c in conns if c["provider"] == "fitbit")
    assert fitbit["connected"] is True and fitbit["scopes"] == [STEPS_SCOPE]
    assert set(fitbit) == {"provider", "display_name", "connected", "scopes", "last_synced_at",
                           "connected_at"}


def test_state_mismatch_rejected(logged_in, google, db):
    _start(logged_in, google)
    r = logged_in.get("/api/oauth/fitbit/callback",
                      params={"state": "attacker-state", "code": "good-code"},
                      follow_redirects=False)
    assert r.status_code == 400
    assert _conn(db) is None
    assert not any(str(req.url) == TOKEN_URL for req in google.requests)


def test_callback_without_state_cookie_rejected(logged_in, google, db):
    q = _start(logged_in, google)
    for c in list(logged_in.cookies.jar):
        if c.name == "sb_oauth_fitbit":
            logged_in.cookies.jar.clear(c.domain, c.path, c.name)
    r = logged_in.get("/api/oauth/fitbit/callback",
                      params={"state": q["state"][0], "code": "good-code"},
                      follow_redirects=False)
    assert r.status_code == 400
    assert _conn(db) is None


def test_state_cookie_bound_to_user(client, google, db):
    client.post("/api/auth/dev-login", json={"email": "alice@example.com"})
    q = _start(client, google)
    client.post("/api/auth/dev-login", json={"email": "mallory@example.com"})
    r = client.get("/api/oauth/fitbit/callback",
                   params={"state": q["state"][0], "code": "good-code"},
                   follow_redirects=False)
    assert r.status_code == 400
    assert _conn(db) is None


def test_provider_error_redirects_with_reason(logged_in, google, db):
    q = _start(logged_in, google)
    r = logged_in.get("/api/oauth/fitbit/callback",
                      params={"state": q["state"][0], "error": "access_denied"},
                      follow_redirects=False)
    assert r.status_code == 302
    assert "status=error" in r.headers["location"] and "access_denied" in r.headers["location"]
    assert _conn(db) is None


def test_wrong_pkce_verifier_fails_exchange(logged_in, google, db):
    q = _start(logged_in, google)
    google.expected_challenge = "something-else"
    r = logged_in.get("/api/oauth/fitbit/callback",
                      params={"state": q["state"][0], "code": "good-code"},
                      follow_redirects=False)
    assert r.status_code == 302 and "exchange_failed" in r.headers["location"]
    assert _conn(db) is None


def test_steps_scope_unticked_is_rejected_and_revoked(logged_in, google, db):
    google.granted_scope = "openid"
    r = _connect(logged_in, google)
    assert "scope_denied" in r.headers["location"]
    assert _conn(db) is None
    assert any(str(req.url) == REVOKE_URL for req in google.requests)


# --- refresh ------------------------------------------------------------------------------------

def _seed_conn(db, expires_in: timedelta, refresh: str | None = REFRESH) -> OAuthConnection:
    u = User(email="r@example.com")
    db.add(u)
    db.flush()
    conn = OAuthConnection(user_id=u.id, provider="fitbit", scopes=STEPS_SCOPE,
                           encrypted_access_token=encrypt_token("old-access"),
                           encrypted_refresh_token=encrypt_token(refresh) if refresh else None,
                           token_expires_at=datetime.now(timezone.utc) + expires_in)
    db.add(conn)
    db.commit()
    return conn


def test_valid_token_is_not_refreshed(db, google):
    conn = _seed_conn(db, timedelta(hours=1))
    assert get_valid_access_token(db, conn) == "old-access"
    assert google.requests == []


def test_token_near_expiry_is_refreshed_and_persisted_encrypted(db, google):
    conn = _seed_conn(db, timedelta(seconds=30))  # inside the 60s leeway
    assert get_valid_access_token(db, conn) == "ya29.refreshed-1"
    db.expire_all()
    stored = db.get(OAuthConnection, conn.id)
    assert "ya29.refreshed-1" not in stored.encrypted_access_token
    assert decrypt_token(stored.encrypted_access_token) == "ya29.refreshed-1"
    assert decrypt_token(stored.encrypted_refresh_token) == REFRESH  # kept
    exp = stored.token_expires_at
    exp = exp if exp.tzinfo else exp.replace(tzinfo=timezone.utc)
    assert exp > datetime.now(timezone.utc) + timedelta(minutes=50)
    # second call uses the stored token, no new refresh
    assert get_valid_access_token(db, stored) == "ya29.refreshed-1"
    assert google.refresh_count == 1


def test_revoked_refresh_token_requires_reauth(db, google):
    conn = _seed_conn(db, timedelta(seconds=-5), refresh="revoked-refresh")
    with pytest.raises(ReauthRequired):
        get_valid_access_token(db, conn)


def test_expired_without_refresh_token_requires_reauth(db, google):
    conn = _seed_conn(db, timedelta(seconds=-5), refresh=None)
    with pytest.raises(ReauthRequired):
        get_valid_access_token(db, conn)


# --- fetching steps -----------------------------------------------------------------------------

def test_fetch_daily_steps_parses_rollup_and_paginates(google):
    out = PROVIDERS["fitbit"].fetch_daily_steps(ACCESS, date(2026, 12, 17), date(2026, 12, 19))
    assert out == [DailySteps(date(2026, 12, 17), 8430), DailySteps(date(2026, 12, 18), 11245),
                   DailySteps(date(2026, 12, 19), 0)]
    calls = [r for r in google.requests if str(r.url) == DAILY_STEPS_URL]
    assert len(calls) == 2
    first = json.loads(calls[0].content)
    assert calls[0].headers["authorization"] == f"Bearer {ACCESS}"
    assert first["windowSizeDays"] == 1
    assert first["range"]["start"]["date"] == {"year": 2026, "month": 12, "day": 17}
    assert first["range"]["end"]["date"] == {"year": 2026, "month": 12, "day": 20}  # exclusive
    assert json.loads(calls[1].content)["pageToken"] == "p2"


def test_fetch_daily_steps_401_raises_reauth(monkeypatch, google):
    monkeypatch.setattr(PROVIDERS["fitbit"], "transport",
                        httpx.MockTransport(lambda r: httpx.Response(401)))
    with pytest.raises(ReauthRequired):
        PROVIDERS["fitbit"].fetch_daily_steps("x", date(2026, 12, 1), date(2026, 12, 2))


# --- disconnect ---------------------------------------------------------------------------------

def test_disconnect_revokes_and_deletes_tokens_but_keeps_ledger(logged_in, google, db):
    _connect(logged_in, google)
    uid = _user(db).id
    db.add(StepLedger(user_id=uid, provider="fitbit", bucket_start=date(2026, 12, 18),
                      bucket_end=date(2026, 12, 19), raw_steps_total=5000,
                      delta_steps_applied=5000, coins_awarded=2500))
    db.commit()

    r = logged_in.delete("/api/oauth/fitbit")
    assert r.status_code == 200
    assert r.json() == {"provider": "fitbit", "disconnected": True, "revoked_at_provider": True}
    revokes = [q for q in google.requests if str(q.url) == REVOKE_URL]
    assert len(revokes) == 1 and parse_qs(revokes[0].content.decode())["token"] == [REFRESH]

    assert _conn(db) is None
    assert db.execute(select(StepLedger).where(StepLedger.user_id == uid)).scalar_one()
    conns = logged_in.get("/api/oauth/connections").json()["connections"]
    assert next(c for c in conns if c["provider"] == "fitbit")["connected"] is False


def test_disconnect_deletes_even_if_provider_revoke_fails(logged_in, google, db):
    _connect(logged_in, google)
    google.revoke_status = 503
    r = logged_in.delete("/api/oauth/fitbit")
    assert r.status_code == 200 and r.json()["revoked_at_provider"] is False
    assert _conn(db) is None


def test_disconnect_when_not_connected_404(logged_in):
    assert logged_in.delete("/api/oauth/fitbit").status_code == 404


# --- mock provider ------------------------------------------------------------------------------

def test_mock_connect_and_disconnect(logged_in, db):
    r = logged_in.get("/api/oauth/mock/start")
    assert r.status_code == 200
    assert r.json() == {"provider": "mock", "authorize_url": None, "connected": True}
    assert logged_in.get("/api/oauth/mock/start").status_code == 200  # idempotent
    conn = _conn(db, "mock")
    assert conn is not None and conn.encrypted_access_token is None
    assert logged_in.delete("/api/oauth/mock").status_code == 200
    assert _conn(db, "mock") is None


def test_mock_unavailable_when_flag_off(logged_in, monkeypatch):
    monkeypatch.setattr(get_settings(), "enable_mock_provider", False)
    assert logged_in.get("/api/oauth/mock/start").status_code == 404
    names = [c["provider"] for c in logged_in.get("/api/oauth/connections").json()["connections"]]
    assert "mock" not in names


# --- data contract ------------------------------------------------------------------------------

def test_data_contract_public(client):
    r = client.get("/api/oauth/data-contract")
    assert r.status_code == 200
    body = r.json()
    assert body["collected"] == [{"data": "Daily step counts", "status": "ON",
                                  "detail": body["collected"][0]["detail"]}]
    never = {i["data"]: i["status"] for i in body["never_requested"]}
    assert never == {"Location / GPS": "NEVER_REQUESTED", "Heart rate": "NEVER_REQUESTED",
                     "Sleep": "NEVER_REQUESTED"}
    fitbit = next(p for p in body["providers"] if p["provider"] == "fitbit")
    assert fitbit["requested_scopes"] == [STEPS_SCOPE]
    assert fitbit["granted_scopes"] is None
    assert fitbit["scope_also_permits"]  # honest disclosure that the scope is broader


def test_data_contract_requested_scopes_avoid_forbidden_families():
    for p in PROVIDERS.values():
        for scope in p.scopes:
            for forbidden in ("location", "sleep", "health_metrics", "heartrate", "heart_rate"):
                assert forbidden not in scope


def test_data_contract_shows_granted_scopes(logged_in, google):
    _connect(logged_in, google)
    body = logged_in.get("/api/oauth/data-contract").json()
    fitbit = next(p for p in body["providers"] if p["provider"] == "fitbit")
    assert fitbit["granted_scopes"] == [STEPS_SCOPE]
