from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from app.api import auth, oauth, steps, wallet
from app.config import get_settings


def create_app() -> FastAPI:
    settings = get_settings()
    if not settings.enable_mock_provider and settings.secret_key == "dev-insecure-secret":
        raise RuntimeError("SECRET_KEY must be set when ENABLE_MOCK_PROVIDER is off")
    app = FastAPI(title="StepBound API", version="0.1.0")

    @app.middleware("http")
    async def reject_cross_site_writes(request: Request, call_next):
        """CSRF guard on top of SameSite=Lax: unsafe methods must come from the frontend origin."""
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = request.headers.get("origin")
            fetch_site = request.headers.get("sec-fetch-site")
            allowed = get_settings().frontend_origin.rstrip("/")
            if (origin and origin.rstrip("/") != allowed) or fetch_site == "cross-site":
                return JSONResponse({"detail": "Cross-site request rejected"}, status_code=403)
        return await call_next(request)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.frontend_origin],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(auth.router, prefix="/api/auth", tags=["auth"])
    app.include_router(oauth.router, prefix="/api/oauth", tags=["oauth"])
    app.include_router(steps.router, prefix="/api/steps", tags=["steps"])
    app.include_router(wallet.router, prefix="/api/me", tags=["wallet"])

    @app.get("/api/health")
    def health() -> dict:
        return {"ok": True}

    return app


app = create_app()
