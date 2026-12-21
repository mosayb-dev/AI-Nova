import os
import asyncio
from datetime import datetime, timezone
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import get_db
from app.routers.auth import current_user
from app.models import User
from app.services.media_budget import (
    ensure_budget_tables,
    reserve_feature_usage,
    finish_feature_usage,
)

router = APIRouter(tags=["AI Image Generation"])

BFL_ENDPOINT = "https://api.bfl.ai/v1/flux-2-pro-preview"
ALLOWED_POLL_HOSTS = {"api.bfl.ai", "api.eu.bfl.ai", "api.us.bfl.ai"}


def ensure_tables(db: Session):
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS media_image_settings (
            id INTEGER PRIMARY KEY,
            enabled INTEGER NOT NULL DEFAULT 0,
            daily_limit INTEGER NOT NULL DEFAULT 5,
            model TEXT NOT NULL DEFAULT 'flux-2-pro-preview',
            monthly_budget_toman INTEGER NOT NULL DEFAULT 0,
            estimated_cost_toman INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT
        )
    """))
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS media_image_usage (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            request_id TEXT,
            model TEXT NOT NULL,
            status TEXT NOT NULL,
            cost REAL NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
    """))
    columns = {row[1] for row in db.execute(text("PRAGMA table_info(media_image_settings)")).all()}
    for name, definition in {
        "monthly_budget_toman": "INTEGER NOT NULL DEFAULT 0",
        "estimated_cost_toman": "INTEGER NOT NULL DEFAULT 0",
    }.items():
        if name not in columns:
            db.execute(text(f"ALTER TABLE media_image_settings ADD COLUMN {name} {definition}"))
    db.execute(text("""
        INSERT OR IGNORE INTO media_image_settings
        (id, enabled, daily_limit, model, monthly_budget_toman, estimated_cost_toman)
        VALUES (1, 0, 5, 'flux-2-pro-preview', 0, 0)
    """))
    db.commit()


def admin_required(user: User = Depends(current_user)):
    if user.role != "admin" or user.status != "active":
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


def get_settings(db: Session):
    ensure_tables(db)
    row = db.execute(text("""
        SELECT enabled, daily_limit, model, monthly_budget_toman, estimated_cost_toman
        FROM media_image_settings WHERE id=1
    """)).mappings().first()
    settings = dict(row)
    settings["configured"] = bool(os.getenv("BFL_API_KEY", "").strip())
    return settings


class ImageSettingsInput(BaseModel):
    enabled: bool = False
    daily_limit: int = Field(default=5, ge=1, le=500)
    monthly_budget_toman: int = Field(default=0, ge=0, le=100000000000)
    estimated_cost_toman: int = Field(default=0, ge=0, le=1000000000)


class ImageGenerateInput(BaseModel):
    prompt: str = Field(min_length=5, max_length=4000)
    width: int = Field(default=1024, ge=512, le=2048)
    height: int = Field(default=1024, ge=512, le=2048)


@router.get("/api/admin/media-image-settings")
def image_settings(
    user: User = Depends(admin_required),
    db: Session = Depends(get_db),
):
    return {"ok": True, **get_settings(db)}


@router.put("/api/admin/media-image-settings")
def update_image_settings(
    data: ImageSettingsInput,
    user: User = Depends(admin_required),
    db: Session = Depends(get_db),
):
    ensure_tables(db)
    ensure_budget_tables(db)
    if data.enabled and not os.getenv("BFL_API_KEY", "").strip():
        raise HTTPException(400, "کلید BFL_API_KEY در تنظیمات سرور ثبت نشده است.")
    if data.enabled and (data.monthly_budget_toman <= 0 or data.estimated_cost_toman <= 0):
        raise HTTPException(422, "برای فعال‌سازی تولید تصویر، سقف هزینه ماهانه و هزینه تخمینی هر درخواست را تعیین کنید.")
    db.execute(text("""
        UPDATE media_image_settings
        SET enabled=:enabled,
            daily_limit=:limit,
            monthly_budget_toman=:budget,
            estimated_cost_toman=:estimate,
            updated_at=:updated
        WHERE id=1
    """), {
        "enabled": int(data.enabled),
        "limit": data.daily_limit,
        "budget": data.monthly_budget_toman,
        "estimate": data.estimated_cost_toman,
        "updated": datetime.now(timezone.utc).isoformat(),
    })
    db.execute(text("""
        UPDATE platform_feature_settings
        SET enabled=:enabled,daily_limit=:limit,
            monthly_budget_toman=:budget,estimated_cost_toman=:estimate,
            updated_at=:updated
        WHERE code='image_generate'
    """), {
        "enabled": int(data.enabled),
        "limit": data.daily_limit,
        "budget": data.monthly_budget_toman,
        "estimate": data.estimated_cost_toman,
        "updated": datetime.now(timezone.utc).isoformat(),
    })
    db.commit()
    return {"ok": True, **get_settings(db)}



@router.get("/api/admin/media-image-usage")
def admin_image_usage(
    user: User = Depends(admin_required),
    db: Session = Depends(get_db),
):
    ensure_tables(db)
    totals = db.execute(text("""
        SELECT COUNT(*) AS requests,
               COALESCE(SUM(cost), 0) AS total_cost
        FROM media_image_usage
        WHERE status='Ready'
    """)).mappings().first()

    rows = db.execute(text("""
        SELECT user_id, request_id, model, status, cost, created_at
        FROM media_image_usage
        ORDER BY id DESC
        LIMIT 50
    """)).mappings().all()

    return {
        "ok": True,
        "total_requests": int(totals["requests"] or 0),
        "total_reported_cost": float(totals["total_cost"] or 0),
        "items": [dict(row) for row in rows],
    }
@router.get("/api/media/images/status")
def image_generation_status(
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if user.status != "active":
        raise HTTPException(status_code=403, detail="User is not active")

    settings = get_settings(db)
    ensure_budget_tables(db)
    today = datetime.now(timezone.utc).date().isoformat()
    used = db.execute(text("""
        SELECT COUNT(*) FROM platform_feature_usage
        WHERE feature_code='image_generate' AND user_id=:uid
          AND substr(created_at, 1, 10)=:today
    """), {"uid": user.id, "today": today}).scalar() or 0

    return {
        "ok": True,
        "enabled": bool(settings["enabled"]),
        "daily_limit": settings["daily_limit"],
        "used_today": used,
        "remaining": max(0, settings["daily_limit"] - used),
    }


@router.post("/api/media/images/generate")
async def generate_image(
    data: ImageGenerateInput,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if user.status != "active":
        raise HTTPException(status_code=403, detail="User is not active")

    settings = get_settings(db)
    if not settings["enabled"]:
        raise HTTPException(
            status_code=403,
            detail="Image generation is disabled by the administrator.",
        )

    api_key = os.getenv("BFL_API_KEY", "").strip()
    if not api_key:
        raise HTTPException(
            status_code=503,
            detail="BFL API key is not configured on the server.",
        )

    reservation = reserve_feature_usage(db, "image_generate", user.id)
    db.commit()
    submitted_to_provider = False

    headers = {
        "accept": "application/json",
        "x-key": api_key,
        "Content-Type": "application/json",
    }
    payload = {
        "prompt": data.prompt,
        "width": data.width,
        "height": data.height,
    }

    try:
        async with httpx.AsyncClient(timeout=45) as client:
            response = await client.post(
                BFL_ENDPOINT,
                headers=headers,
                json=payload,
            )
            response.raise_for_status()
            submitted = response.json()
            submitted_to_provider = True

            polling_url = submitted.get("polling_url")
            request_id = submitted.get("id")

            if not polling_url or not request_id:
                raise RuntimeError("BFL response did not contain polling data.")

            parsed = urlparse(polling_url)
            if parsed.scheme != "https" or parsed.hostname not in ALLOWED_POLL_HOSTS:
                raise RuntimeError("BFL returned an invalid polling URL.")

            result = None
            for _ in range(120):
                await asyncio.sleep(1)
                poll_response = await client.get(
                    polling_url,
                    headers={"accept": "application/json", "x-key": api_key},
                )
                poll_response.raise_for_status()
                result = poll_response.json()
                status = result.get("status")

                if status == "Ready":
                    break
                if status in (
                    "Error", "Failed", "Request Moderated",
                    "Content Moderated"
                ):
                    raise RuntimeError(f"BFL generation failed: {status}")
            else:
                raise TimeoutError("Image generation timed out.")

        image_url = (result or {}).get("result", {}).get("sample")
        if not image_url:
            raise RuntimeError("BFL did not return an image URL.")

        image_host = urlparse(image_url)
        if image_host.scheme != "https":
            raise RuntimeError("BFL returned an invalid image URL.")

        cost = float(submitted.get("cost") or 0)
        db.execute(text("""
            INSERT INTO media_image_usage
            (user_id, request_id, model, status, cost, created_at)
            VALUES (:uid, :rid, :model, 'Ready', :cost, :created)
        """), {
            "uid": user.id,
            "rid": str(request_id),
            "model": settings["model"],
            "cost": cost,
            "created": datetime.now(timezone.utc).isoformat(),
        })
        finish_feature_usage(
            db,
            reservation["reservation_id"],
            success=True,
            actual_cost_toman=reservation["estimated_cost_toman"],
        )
        db.commit()

        return {
            "ok": True,
            "status": "Ready",
            "image_url": image_url,
            "request_id": request_id,
            "model": settings["model"],
            "usage": {
                "used_today": reservation["daily_used"],
                "daily_limit": settings["daily_limit"],
                "remaining": max(0, settings["daily_limit"] - reservation["daily_used"]),
                "estimated_cost_toman": reservation["estimated_cost_toman"],
                "reported_bfl_cost": cost,
            },
        }

    except httpx.HTTPStatusError as exc:
        db.rollback()
        finish_feature_usage(
            db, reservation["reservation_id"], success=False,
            actual_cost_toman=reservation["estimated_cost_toman"] if submitted_to_provider else 0,
        )
        db.commit()
        raise HTTPException(
            status_code=502,
            detail=f"BFL API returned HTTP {exc.response.status_code}.",
        ) from exc
    except (httpx.HTTPError, TimeoutError, RuntimeError, ValueError) as exc:
        db.rollback()
        finish_feature_usage(
            db, reservation["reservation_id"], success=False,
            actual_cost_toman=reservation["estimated_cost_toman"] if submitted_to_provider else 0,
        )
        db.commit()
        raise HTTPException(
            status_code=502,
            detail=str(exc)[:500],
        ) from exc
