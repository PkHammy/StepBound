"""End-to-end API flows through the real routes (mock provider, auth, isolation, CSRF guards).

Everything goes through the `client` / `logged_in` fixtures: dev-login sets the session cookie,
then the same HTTP client drives connect -> mock-sync -> wallet/ledger.
"""
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.models import StepLedger
from app.security import SESSION_COOKIE
from app.services.economy import coins_for_total
from app.services.ledger import utc_today

TODAY = utc_today()


def mock_sync(client, total, day=None):
    body = {"total_steps": total}
    if day is not None:
        body["day"] = day.isoformat()
    r = client.post("/api/steps/mock-sync", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def wallet(client):
    r = client.get("/api/me/wallet")
    assert r.status_code == 200, r.text
    return r.json()


def ledger(client, days=14):
    r = client.get("/api/steps/ledger", params={"days": days})
    assert r.status_code == 200, r.text
    return r.json()["entries"]


# --- happy path ---------------------------------------------------------------------------------

def test_full_mock_flow_login_connect_sync_wallet_ledger(client):
    r = client.post("/api/auth/dev-login", json={"email": "flow@example.com"})
    assert r.status_code == 200
    assert client.get("/api/auth/me").json()["email"] == "flow@example.com"

    assert wallet(client) == {"coins": 0, "scrap": 0, "boss_shards": 0}
    assert ledger(client) == []

    r = client.get("/api/oauth/mock/start")
    assert r.status_code == 200 and r.json()["connected"] is True
    conns = {c["provider"]: c for c in client.get("/api/oauth/connections").json()["connections"]}
    assert conns["mock"]["connected"] is True and conns["fitbit"]["connected"] is False

    body = mock_sync(client, 6001)
    assert body["result"] == {"delta_steps": 6001, "coins_awarded": 3000, "buckets_changed": 1,
                              "coins_balance": 3000}
    assert body["wallet"] == {"coins": 3000, "scrap": 0, "boss_shards": 0}
    assert wallet(client)["coins"] == 3000

    [entry] = ledger(client)
    assert entry["provider"] == "mock"
    assert entry["bucket_start"] == TODAY.isoformat()
    assert entry["bucket_end"] == (TODAY + timedelta(days=1)).isoformat()
    assert (entry["raw_steps_total"], entry["delta_steps_applied"], entry["coins_awarded"]) == \
        (6001, 6001, 3000)


def test_redirect_mode_mock_connect_goes_back_to_frontend(logged_in):
    r = logged_in.get("/api/oauth/mock/start", params={"redirect": "true"},
                      follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"].endswith("/connect?status=ok&provider=mock")


# --- anti-double-mint through the API -----------------------------------------------------------

def test_resync_same_total_mints_nothing(logged_in):
    mock_sync(logged_in, 10_000)
    for _ in range(3):
        body = mock_sync(logged_in, 10_000)
        assert body["result"]["coins_awarded"] == 0
        assert body["result"]["delta_steps"] == 0
        assert body["result"]["buckets_changed"] == 0
    assert wallet(logged_in)["coins"] == coins_for_total(10_000) == 5000
    [entry] = ledger(logged_in)
    assert entry["delta_steps_applied"] == 10_000


@pytest.mark.parametrize("pieces", [
    [14_999, 15_000, 15_001, 22_223],
    [1, 3, 7, 14_998, 15_002, 15_003, 30_001],
    [15_001],
])
def test_split_syncs_across_soft_cap_equal_one_sync(client, pieces):
    final = pieces[-1]
    client.post("/api/auth/dev-login", json={"email": "split@example.com"})
    split_total = sum(mock_sync(client, t)["result"]["coins_awarded"] for t in pieces)

    client.post("/api/auth/dev-login", json={"email": "single@example.com"})
    single = mock_sync(client, final)["result"]["coins_awarded"]

    assert split_total == single == coins_for_total(final)
    assert wallet(client)["coins"] == single
    client.post("/api/auth/dev-login", json={"email": "split@example.com"})
    assert wallet(client)["coins"] == single
    [entry] = ledger(client)
    assert entry["raw_steps_total"] == entry["delta_steps_applied"] == final


def test_decreased_total_is_ignored_and_regrowth_mints_only_excess(logged_in):
    mock_sync(logged_in, 8000)
    body = mock_sync(logged_in, 7000)
    assert body["result"]["coins_awarded"] == 0 and body["result"]["delta_steps"] == 0
    assert body["wallet"]["coins"] == 4000
    assert ledger(logged_in)[0]["raw_steps_total"] == 8000

    body = mock_sync(logged_in, 0)
    assert body["result"]["coins_awarded"] == 0

    body = mock_sync(logged_in, 9000)
    assert body["result"]["delta_steps"] == 1000 and body["result"]["coins_awarded"] == 500
    assert wallet(logged_in)["coins"] == coins_for_total(9000)


def test_separate_days_are_separate_buckets(logged_in):
    yesterday = TODAY - timedelta(days=1)
    mock_sync(logged_in, 20_000, day=yesterday)
    mock_sync(logged_in, 4000, day=TODAY)
    entries = ledger(logged_in)
    assert [e["bucket_start"] for e in entries] == [TODAY.isoformat(), yesterday.isoformat()]
    assert wallet(logged_in)["coins"] == coins_for_total(20_000) + coins_for_total(4000)


def test_mock_sync_validation_writes_nothing(logged_in):
    assert logged_in.post("/api/steps/mock-sync", json={"total_steps": -1}).status_code == 422
    far_future = (TODAY + timedelta(days=5)).isoformat()
    r = logged_in.post("/api/steps/mock-sync", json={"day": far_future, "total_steps": 100})
    assert r.status_code == 422
    # Larger than the 32-bit ledger column: a clean 422 on every database, never a 500.
    r = logged_in.post("/api/steps/mock-sync", json={"total_steps": 2**31})
    assert r.status_code == 422
    assert ledger(logged_in) == [] and wallet(logged_in)["coins"] == 0


def test_mock_sync_disabled_when_flag_off(logged_in, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "enable_mock_provider", False)
    assert logged_in.post("/api/steps/mock-sync", json={"total_steps": 5}).status_code == 404


# --- isolation ----------------------------------------------------------------------------------

def test_two_users_are_isolated(client, db):
    client.post("/api/auth/dev-login", json={"email": "alice@example.com"})
    alice_id = client.get("/api/auth/me").json()["id"]
    client.get("/api/oauth/mock/start")
    mock_sync(client, 12_000)

    client.post("/api/auth/dev-login", json={"email": "bob@example.com"})
    bob_id = client.get("/api/auth/me").json()["id"]
    assert bob_id != alice_id
    assert wallet(client)["coins"] == 0
    assert ledger(client) == []
    conns = {c["provider"]: c for c in client.get("/api/oauth/connections").json()["connections"]}
    assert conns["mock"]["connected"] is False
    # Bob syncing the same day/total mints for Bob, not a "re-sync" of Alice's bucket.
    assert mock_sync(client, 12_000)["result"]["coins_awarded"] == 6000
    # Bob can't disconnect Alice's mock connection (he has none of his own).
    assert client.delete("/api/oauth/mock").status_code == 404

    client.post("/api/auth/dev-login", json={"email": "alice@example.com"})
    assert wallet(client)["coins"] == 6000
    assert len(ledger(client)) == 1
    conns = {c["provider"]: c for c in client.get("/api/oauth/connections").json()["connections"]}
    assert conns["mock"]["connected"] is True

    rows = db.execute(select(StepLedger).order_by(StepLedger.user_id)).scalars().all()
    assert [(r.user_id, r.raw_steps_total) for r in rows] == [(alice_id, 12_000),
                                                                (bob_id, 12_000)]


# --- authentication -----------------------------------------------------------------------------

PUBLIC_ROUTES = {
    ("GET", "/api/health"),
    ("GET", "/api/oauth/data-contract"),
    ("POST", "/api/auth/dev-login"),
    ("POST", "/api/auth/logout"),
}


def _api_routes():
    # Read the OpenAPI schema rather than app.routes: newer FastAPI wraps included routers.
    from app.main import create_app
    for path, ops in create_app().openapi()["paths"].items():
        if path.startswith("/api"):
            for method in ops:
                yield method.upper(), path


def test_route_inventory_is_what_we_expect():
    """If someone adds a route, this fails so the 401 test below gets reviewed for it."""
    assert set(_api_routes()) == PUBLIC_ROUTES | {
        ("GET", "/api/auth/me"),
        ("GET", "/api/oauth/connections"),
        ("GET", "/api/oauth/{provider}/start"),
        ("GET", "/api/oauth/{provider}/callback"),
        ("DELETE", "/api/oauth/{provider}"),
        ("POST", "/api/steps/sync"),
        ("POST", "/api/steps/mock-sync"),
        ("GET", "/api/steps/ledger"),
        ("GET", "/api/me/wallet"),
    }


@pytest.mark.parametrize("method,path", sorted(set(_api_routes()) - PUBLIC_ROUTES))
@pytest.mark.parametrize("cookie", [None, "garbage", "tampered"])
def test_protected_routes_return_401_without_valid_session(client, method, path, cookie):
    if cookie == "tampered":
        r = client.post("/api/auth/dev-login", json={"email": "victim@example.com"})
        raw = r.cookies[SESSION_COOKIE]
        client.cookies.clear()
        client.cookies.set(SESSION_COOKIE, raw[:-3] + ("xyz" if not raw.endswith("xyz") else "abc"))
    elif cookie == "garbage":
        client.cookies.set(SESSION_COOKIE, "not-a-session")
    url = path.replace("{provider}", "fitbit")
    kwargs = {"json": {"total_steps": 1000}} if path.endswith("mock-sync") else {}
    r = client.request(method, url, follow_redirects=False, **kwargs)
    assert r.status_code == 401, (method, path, r.status_code, r.text)


def test_logout_then_protected_routes_are_401_and_nothing_minted(logged_in, db):
    mock_sync(logged_in, 1000)
    assert logged_in.post("/api/auth/logout").status_code == 204
    assert logged_in.post("/api/steps/mock-sync", json={"total_steps": 5000}).status_code == 401
    assert logged_in.get("/api/me/wallet").status_code == 401
    row = db.execute(select(StepLedger)).scalar_one()
    assert row.raw_steps_total == 1000


# --- CSRF guards (SameSite=Lax cookie + JSON-only bodies) ---------------------------------------

def test_session_cookie_is_samesite_lax_httponly(client):
    r = client.post("/api/auth/dev-login", json={"email": "c@example.com"})
    cookie = r.headers["set-cookie"].lower()
    assert "samesite=lax" in cookie and "httponly" in cookie and "path=/" in cookie


@pytest.mark.parametrize("ctype", ["text/plain", "application/x-www-form-urlencoded",
                                   "multipart/form-data; boundary=x"])
def test_simple_cross_site_form_bodies_are_not_parsed_as_json(logged_in, client, ctype):
    """A cross-site HTML form can only send these content types (no CORS preflight). The JSON
    routes must not accept them, so even a same-site attacker page can't forge a mint/login."""
    payload = '{"total_steps": 50000}'
    r = logged_in.post("/api/steps/mock-sync", content=payload, headers={"Content-Type": ctype})
    assert r.status_code == 422
    r = logged_in.post("/api/auth/dev-login", content='{"email": "attacker@example.com"}',
                       headers={"Content-Type": ctype})
    assert r.status_code == 422
    assert wallet(logged_in)["coins"] == 0
    assert logged_in.get("/api/auth/me").json()["email"] == "test@example.com"


def test_cors_only_allows_the_frontend_origin(client):
    from app.config import get_settings
    origin = get_settings().frontend_origin
    r = client.options("/api/steps/mock-sync", headers={
        "Origin": "https://evil.example", "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type"})
    assert r.headers.get("access-control-allow-origin") != "https://evil.example"
    r = client.options("/api/steps/mock-sync", headers={
        "Origin": origin, "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type"})
    assert r.headers.get("access-control-allow-origin") == origin
    assert r.headers.get("access-control-allow-credentials") == "true"


def test_cross_site_write_rejected(logged_in):
    r = logged_in.post("/api/steps/mock-sync", json={"total_steps": 100},
                       headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    r = logged_in.post("/api/steps/mock-sync", json={"total_steps": 100},
                       headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    r = logged_in.post("/api/steps/mock-sync", json={"total_steps": 100},
                       headers={"Origin": "http://localhost:5173"})
    assert r.status_code == 200
