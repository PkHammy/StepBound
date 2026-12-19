"""Token encryption, session cookies and short-lived OAuth state cookies.

* OAuth tokens are encrypted at rest with Fernet (``settings.token_encryption_key``).
* The app session is a signed (itsdangerous), HttpOnly, SameSite=Lax cookie holding only the
  user id; nothing secret is stored in it.
* OAuth ``state`` + PKCE ``code_verifier`` live in a separate signed cookie that expires after
  10 minutes, so no half-finished OAuth flows are written to the database.
"""
import base64
import hashlib
import secrets
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from fastapi import Request, Response
from itsdangerous import BadSignature, URLSafeTimedSerializer

from app.config import get_settings

SESSION_COOKIE = "sb_session"
SESSION_MAX_AGE = 30 * 24 * 3600  # 30 days
OAUTH_STATE_COOKIE_PREFIX = "sb_oauth_"
OAUTH_STATE_MAX_AGE = 10 * 60  # 10 minutes
OAUTH_COOKIE_PATH = "/api/oauth"


class TokenEncryptionError(RuntimeError):
    pass


# --- Token encryption ---------------------------------------------------------------------------

def _fernet() -> Fernet:
    key = get_settings().token_encryption_key
    if not key:
        raise TokenEncryptionError(
            "TOKEN_ENCRYPTION_KEY is not set. Generate one with: python -c \"from "
            "cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\"")
    try:
        return Fernet(key.encode() if isinstance(key, str) else key)
    except (ValueError, TypeError) as exc:
        raise TokenEncryptionError(
            "TOKEN_ENCRYPTION_KEY is not a valid Fernet key (32 url-safe base64 bytes)") from exc


def encrypt_token(plaintext: str) -> str:
    return _fernet().encrypt(plaintext.encode()).decode()


def decrypt_token(ciphertext: str) -> str:
    try:
        return _fernet().decrypt(ciphertext.encode()).decode()
    except InvalidToken as exc:
        raise TokenEncryptionError("stored token could not be decrypted (wrong key?)") from exc


# --- Signing helpers ----------------------------------------------------------------------------

def _serializer(salt: str) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(get_settings().secret_key, salt=salt)


def _secure_cookies() -> bool:
    return get_settings().frontend_origin.startswith("https://")


# --- Session cookie -----------------------------------------------------------------------------

def set_session_cookie(response: Response, user_id: int) -> None:
    token = _serializer("session").dumps({"uid": user_id})
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_MAX_AGE, httponly=True,
                        samesite="lax", secure=_secure_cookies(), path="/")


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="lax",
                           secure=_secure_cookies())


def read_session_user_id(request: Request) -> int | None:
    raw = request.cookies.get(SESSION_COOKIE)
    if not raw:
        return None
    try:
        data = _serializer("session").loads(raw, max_age=SESSION_MAX_AGE)
    except BadSignature:  # includes SignatureExpired
        return None
    uid = data.get("uid") if isinstance(data, dict) else None
    return uid if isinstance(uid, int) else None


# --- OAuth state + PKCE -------------------------------------------------------------------------

def new_state() -> str:
    return secrets.token_urlsafe(32)


def new_code_verifier() -> str:
    # RFC 7636: 43-128 chars from the unreserved set; token_urlsafe(64) gives 86 chars.
    return secrets.token_urlsafe(64)


def code_challenge_s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _state_cookie_name(provider: str) -> str:
    return OAUTH_STATE_COOKIE_PREFIX + provider


def set_oauth_state_cookie(response: Response, provider: str, state: str, verifier: str,
                           user_id: int) -> None:
    token = _serializer("oauth-state").dumps(
        {"state": state, "verifier": verifier, "uid": user_id, "provider": provider})
    response.set_cookie(_state_cookie_name(provider), token, max_age=OAUTH_STATE_MAX_AGE,
                        httponly=True, samesite="lax", secure=_secure_cookies(),
                        path=OAUTH_COOKIE_PATH)


def clear_oauth_state_cookie(response: Response, provider: str) -> None:
    response.delete_cookie(_state_cookie_name(provider), path=OAUTH_COOKIE_PATH, httponly=True,
                           samesite="lax", secure=_secure_cookies())


def read_oauth_state_cookie(request: Request, provider: str) -> dict[str, Any] | None:
    raw = request.cookies.get(_state_cookie_name(provider))
    if not raw:
        return None
    try:
        data = _serializer("oauth-state").loads(raw, max_age=OAUTH_STATE_MAX_AGE)
    except BadSignature:
        return None
    if not isinstance(data, dict) or data.get("provider") != provider:
        return None
    return data
