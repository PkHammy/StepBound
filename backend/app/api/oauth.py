"""Connecting step providers (OAuth 2.0 + PKCE) and the user-facing data contract.

Tokens never leave the server: no response model in this module has a token field.
"""
import logging
import secrets
from datetime import datetime
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_optional_user
from app.config import get_settings
from app.db import get_db
from app.models import OAuthConnection, User
from app.providers import PROVIDERS, available_providers, get_provider, store_tokens
from app.providers.fitbit import STEPS_SCOPE, ProviderNotConfigured
from app.security import (TokenEncryptionError, clear_oauth_state_cookie, decrypt_token,
                          new_code_verifier, new_state, read_oauth_state_cookie,
                          set_oauth_state_cookie)

log = logging.getLogger(__name__)
router = APIRouter()


# --- Schemas ------------------------------------------------------------------------------------

class ConnectionOut(BaseModel):
    provider: str
    display_name: str
    connected: bool
    scopes: list[str]
    last_synced_at: datetime | None
    connected_at: datetime | None


class ConnectionsResponse(BaseModel):
    connections: list[ConnectionOut]


class StartResponse(BaseModel):
    provider: str
    authorize_url: str | None
    connected: bool


class DisconnectResponse(BaseModel):
    provider: str
    disconnected: bool
    revoked_at_provider: bool


class ContractItem(BaseModel):
    data: str
    status: str  # "ON" | "NEVER_REQUESTED"
    detail: str


class ProviderScopes(BaseModel):
    provider: str
    requested_scopes: list[str]
    granted_scopes: list[str] | None  # None when not connected / not logged in
    scope_also_permits: list[str]
    note: str


class DataContractResponse(BaseModel):
    collected: list[ContractItem]
    never_requested: list[ContractItem]
    providers: list[ProviderScopes]
    retention: str


# --- Helpers ------------------------------------------------------------------------------------

def _display_name(name: str) -> str:
    p = PROVIDERS.get(name)
    return getattr(p, "display_name", name)


def _get_conn(db: Session, user_id: int, provider: str) -> OAuthConnection | None:
    return db.execute(select(OAuthConnection).where(
        OAuthConnection.user_id == user_id, OAuthConnection.provider == provider)
    ).scalar_one_or_none()


def _provider_or_404(name: str):
    try:
        return get_provider(name)
    except KeyError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Unknown provider: {name}") from None


def _frontend_redirect(provider: str, ok: bool, reason: str | None = None) -> RedirectResponse:
    params = {"status": "ok" if ok else "error", "provider": provider}
    if reason:
        params["reason"] = reason
    url = get_settings().frontend_origin.rstrip("/") + "/connect?" + urlencode(params)
    resp = RedirectResponse(url, status_code=status.HTTP_302_FOUND)
    clear_oauth_state_cookie(resp, provider)
    return resp


def _best_effort_revoke(provider, conn: OAuthConnection) -> bool:
    enc = conn.encrypted_refresh_token or conn.encrypted_access_token
    if provider is None or not enc:
        return False
    try:
        provider.revoke(decrypt_token(enc))
        return True
    except (httpx.HTTPError, TokenEncryptionError) as exc:
        log.warning("revoke at %s failed: %s", conn.provider, type(exc).__name__)
        return False


# --- Routes -------------------------------------------------------------------------------------

@router.get("/connections", response_model=ConnectionsResponse)
def list_connections(user: User = Depends(get_current_user),
                     db: Session = Depends(get_db)) -> ConnectionsResponse:
    conns = {c.provider: c for c in db.execute(
        select(OAuthConnection).where(OAuthConnection.user_id == user.id)).scalars()}
    names = available_providers() + sorted(n for n in conns if n not in available_providers())
    out = []
    for name in names:
        c = conns.get(name)
        out.append(ConnectionOut(
            provider=name, display_name=_display_name(name), connected=c is not None,
            scopes=c.scopes.split() if c and c.scopes else [],
            last_synced_at=c.last_synced_at if c else None,
            connected_at=c.created_at if c else None))
    return ConnectionsResponse(connections=out)


@router.get("/data-contract", response_model=DataContractResponse)
def data_contract(user: User | None = Depends(get_optional_user),
                  db: Session = Depends(get_db)) -> DataContractResponse:
    granted: dict[str, list[str]] = {}
    if user is not None:
        for c in db.execute(select(OAuthConnection).where(
                OAuthConnection.user_id == user.id)).scalars():
            granted[c.provider] = c.scopes.split() if c.scopes else []

    providers = [ProviderScopes(
        provider="fitbit",
        requested_scopes=list(PROVIDERS["fitbit"].scopes),
        granted_scopes=granted.get("fitbit"),
        scope_also_permits=[
            "exercise sessions", "distance", "floors", "calories", "active minutes",
            "time and calories in heart-rate zones", "VO2 max", "speed, cadence, stride length",
        ],
        note=("Google has no steps-only permission. Steps sit inside the 'activity and fitness' "
              "read permission, which also covers the items listed. StepBound only ever calls "
              "the daily step total endpoint and stores only one number per day."),
    )]
    if get_settings().enable_mock_provider:
        providers.append(ProviderScopes(
            provider="mock", requested_scopes=list(PROVIDERS["mock"].scopes),
            granted_scopes=granted.get("mock"), scope_also_permits=[],
            note="Development only. No external account; you type the step totals."))

    return DataContractResponse(
        collected=[ContractItem(
            data="Daily step counts", status="ON",
            detail="One total per calendar day, used to award coins. Nothing finer-grained.")],
        never_requested=[
            ContractItem(data="Location / GPS", status="NEVER_REQUESTED",
                         detail="The location permission is never requested."),
            ContractItem(data="Heart rate", status="NEVER_REQUESTED",
                         detail="The heart-rate / health-metrics permission is never requested."),
            ContractItem(data="Sleep", status="NEVER_REQUESTED",
                         detail="The sleep permission is never requested."),
        ],
        providers=providers,
        retention=("Disconnecting revokes access at the provider and deletes the stored tokens. "
                   "Your step and coin history stays so your game progress is kept."),
    )


@router.get("/{provider}/start", response_model=StartResponse)
def start(provider: str, request: Request, redirect: bool = False,
          user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    p = _provider_or_404(provider)

    if provider == "mock":
        conn = _get_conn(db, user.id, "mock")
        if conn is None:
            db.add(OAuthConnection(user_id=user.id, provider="mock", scopes=" ".join(p.scopes)))
            db.commit()
        if redirect:
            return _frontend_redirect("mock", ok=True)
        return StartResponse(provider="mock", authorize_url=None, connected=True)

    state, verifier = new_state(), new_code_verifier()
    try:
        url = p.authorize_url(state, verifier)
    except ProviderNotConfigured as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc

    if redirect:
        resp = RedirectResponse(url, status_code=status.HTTP_302_FOUND)
        set_oauth_state_cookie(resp, provider, state, verifier, user.id)
        return resp
    resp = JSONResponse(StartResponse(provider=provider, authorize_url=url,
                                      connected=False).model_dump())
    set_oauth_state_cookie(resp, provider, state, verifier, user.id)
    return resp


@router.get("/{provider}/callback")
def callback(provider: str, request: Request, state: str | None = None, code: str | None = None,
             error: str | None = None, user: User = Depends(get_current_user),
             db: Session = Depends(get_db)) -> RedirectResponse:
    p = _provider_or_404(provider)
    saved = read_oauth_state_cookie(request, provider)
    if (saved is None or not state or saved.get("uid") != user.id
            or not secrets.compare_digest(str(saved.get("state", "")), state)):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid or expired OAuth state")

    if error or not code:
        return _frontend_redirect(provider, ok=False, reason=error or "missing_code")

    try:
        tokens = p.exchange_code(code, saved["verifier"])
    except (httpx.HTTPError, ProviderNotConfigured) as exc:
        log.warning("token exchange with %s failed: %s", provider, type(exc).__name__)
        return _frontend_redirect(provider, ok=False, reason="exchange_failed")

    if provider == "fitbit" and tokens.scopes and STEPS_SCOPE not in tokens.scopes:
        # Granular consent: the user unticked step access. Don't keep a useless grant.
        try:
            p.revoke(tokens.refresh_token or tokens.access_token)
        except httpx.HTTPError:
            pass
        return _frontend_redirect(provider, ok=False, reason="scope_denied")

    conn = _get_conn(db, user.id, provider)
    if conn is None:
        conn = OAuthConnection(user_id=user.id, provider=provider)
        db.add(conn)
    store_tokens(conn, tokens)
    if not tokens.scopes:
        conn.scopes = " ".join(p.scopes)
    db.commit()
    return _frontend_redirect(provider, ok=True)


@router.delete("/{provider}", response_model=DisconnectResponse)
def disconnect(provider: str, user: User = Depends(get_current_user),
               db: Session = Depends(get_db)) -> DisconnectResponse:
    conn = _get_conn(db, user.id, provider)
    if conn is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No {provider} connection")
    revoked = _best_effort_revoke(PROVIDERS.get(provider), conn)
    # Deleting the row deletes the encrypted tokens. step_ledger rows are untouched.
    db.delete(conn)
    db.commit()
    return DisconnectResponse(provider=provider, disconnected=True, revoked_at_provider=revoked)
