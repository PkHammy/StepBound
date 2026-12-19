"""Provider registry and token lifecycle helpers."""
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import OAuthConnection
from app.providers.base import DailySteps, ReauthRequired, StepProvider, TokenSet
from app.providers.fitbit import FitbitProvider
from app.providers.mock import MockProvider
from app.security import decrypt_token, encrypt_token

__all__ = ["DailySteps", "ReauthRequired", "StepProvider", "TokenSet", "PROVIDERS",
           "get_provider", "available_providers", "get_valid_access_token", "store_tokens"]

REFRESH_LEEWAY = timedelta(seconds=60)

PROVIDERS: dict[str, StepProvider] = {
    "fitbit": FitbitProvider(),
    "mock": MockProvider(),
}


def get_provider(name: str) -> StepProvider:
    """Raises KeyError for unknown providers (and for "mock" when ENABLE_MOCK_PROVIDER is off)."""
    if name == "mock" and not get_settings().enable_mock_provider:
        raise KeyError(name)
    return PROVIDERS[name]


def available_providers() -> list[str]:
    return [n for n in PROVIDERS if n != "mock" or get_settings().enable_mock_provider]


def _aware(dt: datetime | None) -> datetime | None:
    # SQLite drops tzinfo; everything we store is UTC.
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def store_tokens(conn: OAuthConnection, tokens: TokenSet) -> None:
    """Encrypt and put a TokenSet on the connection row (caller commits)."""
    conn.encrypted_access_token = encrypt_token(tokens.access_token)
    if tokens.refresh_token:
        conn.encrypted_refresh_token = encrypt_token(tokens.refresh_token)
    conn.token_expires_at = tokens.expires_at
    if tokens.scopes:
        conn.scopes = " ".join(tokens.scopes)


def get_valid_access_token(db: Session, conn: OAuthConnection) -> str:
    """Return a usable access token, refreshing (and persisting the new encrypted tokens) when it
    expires within 60 seconds. Raises ReauthRequired if the grant can't be refreshed."""
    if not conn.encrypted_access_token:
        if conn.provider == "mock":
            return "mock-access"
        raise ReauthRequired(f"{conn.provider}: no stored token; reconnect required")

    expires_at = _aware(conn.token_expires_at)
    if expires_at is None or expires_at - REFRESH_LEEWAY > datetime.now(timezone.utc):
        return decrypt_token(conn.encrypted_access_token)

    if not conn.encrypted_refresh_token:
        raise ReauthRequired(f"{conn.provider}: access token expired; reconnect required")
    provider = get_provider(conn.provider)
    tokens = provider.refresh(decrypt_token(conn.encrypted_refresh_token))
    store_tokens(conn, tokens)
    db.commit()
    return tokens.access_token
