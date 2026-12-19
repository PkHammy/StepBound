"""Mock provider for development: no external calls, no real tokens.

Steps for "mock" are entered through POST /api/steps/mock-sync, so fetch_daily_steps is empty.
"""
from datetime import date

from app.providers.base import DailySteps, TokenSet


class MockProvider:
    name = "mock"
    display_name = "Mock (development only)"
    scopes = ["mock.steps"]

    def authorize_url(self, state: str, code_verifier: str) -> str:
        return ""  # connecting needs no redirect

    def exchange_code(self, code: str, code_verifier: str) -> TokenSet:
        return TokenSet(access_token="mock-access", refresh_token=None, expires_at=None,
                        scopes=list(self.scopes))

    def refresh(self, refresh_token: str) -> TokenSet:
        return TokenSet(access_token="mock-access", refresh_token=refresh_token,
                        scopes=list(self.scopes))

    def revoke(self, token: str) -> None:
        return None

    def fetch_daily_steps(self, access_token: str, start: date, end: date) -> list[DailySteps]:
        return []
