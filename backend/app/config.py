from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://stepbound:stepbound@localhost:5432/stepbound"
    secret_key: str = "dev-insecure-secret"
    token_encryption_key: str = ""  # Fernet key; required when storing real tokens
    frontend_origin: str = "http://localhost:5173"
    # Dev-only: email login with no password and the mock step provider. Never enable in production.
    enable_mock_provider: bool = False

    # "fitbit" provider = Google Health API (Fitbit Web API shut down Nov 2026).
    # Use a Google Cloud OAuth web client; see docs/GOOGLE_SETUP.md.
    fitbit_client_id: str = ""
    fitbit_client_secret: str = ""
    fitbit_redirect_uri: str = "http://localhost:8000/api/oauth/fitbit/callback"

    # Economy (blueprint section 3)
    coins_per_step: float = 0.5
    daily_soft_cap_steps: int = 15_000
    coins_per_step_after_cap: float = 0.25


@lru_cache
def get_settings() -> Settings:
    return Settings()
