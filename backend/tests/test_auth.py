import pytest
from cryptography.fernet import Fernet

from app import security
from app.config import get_settings
from app.security import (SESSION_COOKIE, TokenEncryptionError, decrypt_token, encrypt_token)


@pytest.fixture()
def settings():
    return get_settings()


def test_encrypt_decrypt_round_trip():
    ct = encrypt_token("secret-access-token")
    assert ct != "secret-access-token"
    assert "secret-access-token" not in ct
    assert decrypt_token(ct) == "secret-access-token"
    # Fernet is randomised: same plaintext, different ciphertext.
    assert encrypt_token("secret-access-token") != ct


def test_missing_encryption_key_is_a_clear_error(monkeypatch, settings):
    monkeypatch.setattr(settings, "token_encryption_key", "")
    with pytest.raises(TokenEncryptionError, match="TOKEN_ENCRYPTION_KEY is not set"):
        encrypt_token("x")


def test_wrong_key_cannot_decrypt(monkeypatch, settings):
    ct = encrypt_token("x")
    monkeypatch.setattr(settings, "token_encryption_key", Fernet.generate_key().decode())
    with pytest.raises(TokenEncryptionError):
        decrypt_token(ct)


def test_pkce_challenge_matches_rfc7636_example():
    # RFC 7636 appendix B
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    assert security.code_challenge_s256(verifier) == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


def test_me_requires_login(client):
    assert client.get("/api/auth/me").status_code == 401


def test_dev_login_sets_httponly_session_cookie(client):
    r = client.post("/api/auth/dev-login", json={"email": "Alice@Example.com"})
    assert r.status_code == 200
    assert r.json()["email"] == "alice@example.com"
    set_cookie = r.headers["set-cookie"]
    assert set_cookie.startswith(SESSION_COOKIE + "=")
    low = set_cookie.lower()
    assert "httponly" in low and "samesite=lax" in low and "max-age=2592000" in low

    me = client.get("/api/auth/me")
    assert me.status_code == 200 and me.json()["email"] == "alice@example.com"


def test_dev_login_reuses_existing_user(client):
    a = client.post("/api/auth/dev-login", json={"email": "bob@example.com"}).json()
    b = client.post("/api/auth/dev-login", json={"email": "BOB@example.com"}).json()
    assert a["id"] == b["id"]


def test_dev_login_rejects_bad_email(client):
    assert client.post("/api/auth/dev-login", json={"email": "not-an-email"}).status_code == 422


def test_dev_login_disabled_when_flag_off(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "enable_mock_provider", False)
    r = client.post("/api/auth/dev-login", json={"email": "test@example.com"})
    assert r.status_code == 404
    assert SESSION_COOKIE not in r.cookies


def test_logout_clears_session(logged_in):
    assert logged_in.get("/api/auth/me").status_code == 200
    r = logged_in.post("/api/auth/logout")
    assert r.status_code == 204
    assert logged_in.get("/api/auth/me").status_code == 401


def test_tampered_session_cookie_rejected(logged_in):
    raw = logged_in.cookies.get(SESSION_COOKIE)
    logged_in.cookies.clear()
    logged_in.cookies.set(SESSION_COOKIE, raw[:-2] + ("AA" if not raw.endswith("AA") else "BB"))
    assert logged_in.get("/api/auth/me").status_code == 401


def test_session_signed_with_other_secret_rejected(logged_in, monkeypatch):
    monkeypatch.setattr(get_settings(), "secret_key", "a-different-secret")
    assert logged_in.get("/api/auth/me").status_code == 401
