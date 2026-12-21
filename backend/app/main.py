from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import (
    CORS_ORIGINS,
    ADMIN_EMAIL,
    ADMIN_PASSWORD
)

from app.database import init_database, SessionLocal

from app.models import (
    Plan,
    ProviderSetting,
    User
)

from app.security import hash_password
from stage7_migration import run_migration

from app.routers import (
    billing,
    auth,
    bot,
    admin,
    chat,
    media,
    media_images,
    media_video,
    agents,
    referrals,
    automation,
    platform_controls,
    marketplace,
    management_9_12,
    stage7_admin
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_database()
    run_migration()

    with SessionLocal() as db:
        free_plan = db.scalar(
            select(Plan).where(Plan.code == "free")
        )

        if free_plan is None:
            db.add(
                Plan(
                    code="free",
                    name="رایگان",
                    description="۵۰ پیام روزانه",
                    price_toman=0,
                    daily_message_limit=50,
                    is_active=True
                )
            )

        default_providers = {
            "openai": "gpt-4.1-mini",
            "gemini": "gemini-2.5-flash",
            "groq": "openai/gpt-oss-120b",
            "cloudflare": "@cf/qwen/qwen3.8-27b"
        }

        for provider, model in default_providers.items():
            existing = db.scalar(
                select(ProviderSetting).where(
                    ProviderSetting.provider == provider
                )
            )

            if existing is None:
                db.add(
                    ProviderSetting(
                        provider=provider,
                        enabled=False,
                        model=model
                    )
                )

        if ADMIN_EMAIL and ADMIN_PASSWORD:
            if len(ADMIN_PASSWORD) < 12:
                raise RuntimeError(
                    "ADMIN_PASSWORD must contain at least 12 characters"
                )

            admin_user = db.scalar(
                select(User).where(User.email == ADMIN_EMAIL)
            )

            if admin_user is None:
                admin_user = User(
                    email=ADMIN_EMAIL,
                    full_name="AI Nova Administrator",
                    password_hash=hash_password(ADMIN_PASSWORD),
                    role="admin",
                    status="active"
                )
                db.add(admin_user)
            else:
                admin_user.role = "admin"
                admin_user.status = "active"

                if not admin_user.password_hash:
                    admin_user.password_hash = hash_password(
                        ADMIN_PASSWORD
                    )

        db.commit()

    yield


app = FastAPI(
    title="AI Nova API",
    description="AI Nova platform API",
    version="2.0.0",
    lifespan=lifespan
)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        response = await call_next(request)

        response.headers.setdefault(
            "X-Content-Type-Options",
            "nosniff"
        )

        response.headers.setdefault(
            "X-Frame-Options",
            "DENY"
        )

        response.headers.setdefault(
            "Referrer-Policy",
            "strict-origin-when-cross-origin"
        )

        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=()"
        )

        if request.url.path.startswith("/api/admin"):
            response.headers["Cache-Control"] = "no-store"

        return response


app.add_middleware(SecurityHeadersMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=[
        "GET",
        "POST",
        "PUT",
        "PATCH",
        "DELETE",
        "OPTIONS"
    ],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "X-Bot-Secret"
    ]
)


app.include_router(billing.router)
app.include_router(auth.router)
app.include_router(bot.router)
app.include_router(admin.router)
app.include_router(chat.router)
app.include_router(media.router)
app.include_router(media_images.router)
app.include_router(media_video.router)
app.include_router(agents.router)
app.include_router(referrals.router)
app.include_router(automation.router)
app.include_router(platform_controls.router)
app.include_router(marketplace.router)
app.include_router(management_9_12.router)
app.include_router(stage7_admin.router)


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "service": "ainova-api",
        "version": "2.0.0"
    }


@app.get("/api/health/database")
def database_health():
    from sqlalchemy import text
    from app.database import engine

    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))

    return {
        "status": "ok",
        "database": "connected"
    }


ROOT = Path(__file__).resolve().parents[2]

ADMIN_DIR = ROOT / "admin"
FRONTEND_DIR = ROOT / "frontend"

if ADMIN_DIR.exists():
    app.mount(
        "/admin",
        StaticFiles(directory=ADMIN_DIR, html=True),
        name="admin"
    )

if FRONTEND_DIR.exists():
    app.mount(
        "/",
        StaticFiles(directory=FRONTEND_DIR, html=True),
        name="frontend"
    )
