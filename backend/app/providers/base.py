"""Provider interface shared by the OAuth layer and the step-sync service."""
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Protocol

import httpx


@dataclass(frozen=True)
class DailySteps:
    day: date
    steps: int  # cumulative total for that provider-local day


@dataclass(frozen=True)
class TokenSet:
    access_token: str
    refresh_token: str | None = None
    expires_at: datetime | None = None  # timezone-aware UTC
    scopes: list[str] = field(default_factory=list)


class ReauthRequired(httpx.HTTPError):
    """The stored grant can no longer be used (expired with no refresh token, or revoked at the
    provider). The user has to reconnect. Subclasses httpx.HTTPError so callers that already
    handle provider HTTP failures (e.g. /api/steps/sync -> 502) handle this too."""


class StepProvider(Protocol):
    name: str
    scopes: list[str]

    def authorize_url(self, state: str, code_verifier: str) -> str: ...

    def exchange_code(self, code: str, code_verifier: str) -> TokenSet: ...

    def refresh(self, refresh_token: str) -> TokenSet: ...

    def revoke(self, token: str) -> None: ...

    def fetch_daily_steps(self, access_token: str, start: date, end: date) -> list[DailySteps]: ...
