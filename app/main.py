import asyncio
from contextlib import suppress
from app.services import tool_policy as policy_service
from app.routers import tool_policy
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings
from app.core.credentials import ensure_vertex_credentials_env
from app.core.firebase import initialize_firebase_app
from app.routers import auth, users, generation, images, videos, templates, notifications, profile, settings, subscriptions, credits, rewards, upload, webhooks, billing


@asynccontextmanager
async def lifespan(app: FastAPI):
    initialize_firebase_app()
    # Keep Firebase initialization ahead of Vertex ADC preparation. Firebase
    # must never accidentally inherit the Vertex service account.
    ensure_vertex_credentials_env()
    policy_service.restore_cache()
    await asyncio.to_thread(policy_service.refresh)
    policy_task = asyncio.create_task(policy_service.refresh_loop())
    try:
        yield
    finally:
        policy_task.cancel()
        with suppress(asyncio.CancelledError):
            await policy_task


def create_app() -> FastAPI:
    app_settings = get_settings()
    app = FastAPI(
        title="Lumora AI API",
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/docs" if app_settings.app_env == "development" else None,
        openapi_url="/openapi.json",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.allowed_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    prefix = app_settings.api_prefix
    app.include_router(tool_policy.router, prefix=f"{prefix}/tool-policy", tags=["configuration"])
    app.include_router(auth.router, prefix=f"{prefix}/auth", tags=["auth"])
    app.include_router(users.router, prefix=f"{prefix}/users", tags=["users"])
    app.include_router(generation.router, prefix=f"{prefix}/generation", tags=["generation"])
    app.include_router(images.router, prefix=f"{prefix}/images", tags=["images"])
    app.include_router(videos.router, prefix=f"{prefix}/videos", tags=["videos"])
    app.include_router(templates.router, prefix=f"{prefix}/templates", tags=["templates"])
    app.include_router(notifications.router, prefix=f"{prefix}/notifications", tags=["notifications"])
    app.include_router(profile.router, prefix=f"{prefix}/profile", tags=["profile"])
    app.include_router(settings.router, prefix=f"{prefix}/settings", tags=["settings"])
    app.include_router(subscriptions.router, prefix=f"{prefix}/subscriptions", tags=["subscriptions"])
    app.include_router(credits.router, prefix=f"{prefix}/credits", tags=["credits"])
    app.include_router(rewards.router, prefix=f"{prefix}/rewards", tags=["rewards"])
    app.include_router(upload.router, prefix=f"{prefix}/upload", tags=["upload"])
    app.include_router(webhooks.router, prefix=f"{prefix}/webhooks", tags=["webhooks"])
    app.include_router(billing.router, prefix=f"{prefix}/billing", tags=["billing"])

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    return app


app = create_app()
