from datetime import datetime, timezone
from urllib.parse import urlparse
import os

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from app.routers.auth import current_user
from app.services.bfl_video import BFLVideoError, bfl_video_client
from app.services.media_budget import (
    ensure_budget_tables,
    finish_feature_usage,
    feature_usage_summary,
    reserve_feature_usage,
)

router = APIRouter(tags=["AI Video Generation"])


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def ensure_tables(db: Session):
    ensure_budget_tables(db)
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS media_video_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            request_id TEXT,
            polling_url TEXT NOT NULL,
            prompt TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Processing',
            video_url TEXT,
            reservation_id INTEGER NOT NULL,
            estimated_cost_toman INTEGER NOT NULL DEFAULT 0,
            reported_cost_credits REAL,
            last_polled_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """))
    columns = {row[1] for row in db.execute(text("PRAGMA table_info(media_video_jobs)")).all()}
    if "reported_cost_credits" not in columns:
        db.execute(text("ALTER TABLE media_video_jobs ADD COLUMN reported_cost_credits REAL"))
    db.execute(text("""
        CREATE INDEX IF NOT EXISTS ix_media_video_user
        ON media_video_jobs(user_id, id)
    """))
    db.commit()


class VideoSettingsInput(BaseModel):
    enabled: bool = False
    daily_limit: int = Field(default=2, ge=1, le=100)
    monthly_budget_toman: int = Field(default=0, ge=0, le=100000000000)
    estimated_cost_toman: int = Field(default=0, ge=0, le=1000000000)


class VideoGenerateInput(BaseModel):
    prompt: str = Field(min_length=10, max_length=10000)
    aspect_ratio: str = Field(default="16:9", pattern="^(auto|21:9|2:1|16:9|4:3|1:1|3:4|9:16|9:21)$")
    duration: int = Field(default=6, ge=5, le=20)
    resolution: str = Field(default="hd", pattern="^(hd|fhd|qhd|uhd)$")
    mode: str = Field(default="quality", pattern="^(fast|quality)$")


def admin_required(user: User = Depends(current_user)):
    if user.role != "admin" or user.status != "active":
        raise HTTPException(403, "Active administrator access required")
    return user


def video_feature(db: Session):
    ensure_budget_tables(db)
    row = db.execute(text("""
        SELECT enabled,daily_limit,monthly_budget_toman,estimated_cost_toman
        FROM platform_feature_settings WHERE code='video_generate'
    """)).mappings().first()
    result = dict(row) if row else {
        "enabled": 0, "daily_limit": 2,
        "monthly_budget_toman": 0, "estimated_cost_toman": 0,
    }
    result["configured"] = bool(os.getenv("BFL_API_KEY", "").strip())
    return result


@router.get("/api/admin/media-video-settings")
def get_video_settings(admin: User = Depends(admin_required), db: Session = Depends(get_db)):
    settings = video_feature(db)
    return {
        "enabled": bool(settings["enabled"]),
        "daily_limit": int(settings["daily_limit"]),
        "monthly_budget_toman": int(settings["monthly_budget_toman"]),
        "estimated_cost_toman": int(settings["estimated_cost_toman"]),
        "configured": bool(settings.get("configured")),
    }


@router.put("/api/admin/media-video-settings")
def update_video_settings(data: VideoSettingsInput, admin: User = Depends(admin_required), db: Session = Depends(get_db)):
    ensure_budget_tables(db)
    if data.enabled and not os.getenv("BFL_API_KEY", "").strip():
        raise HTTPException(400, "کلید BFL_API_KEY در تنظیمات سرور ثبت نشده است.")
    if data.enabled and (data.monthly_budget_toman <= 0 or data.estimated_cost_toman <= 0):
        raise HTTPException(422, "برای فعال‌سازی تولید ویدئو، سقف هزینه ماهانه و هزینه تخمینی هر درخواست را تعیین کنید.")
    db.execute(text("""
        UPDATE platform_feature_settings
        SET enabled=:enabled,daily_limit=:daily_limit,
            monthly_budget_toman=:budget,estimated_cost_toman=:estimate,
            updated_at=:updated
        WHERE code='video_generate'
    """), {
        "enabled": int(data.enabled),
        "daily_limit": data.daily_limit,
        "budget": data.monthly_budget_toman,
        "estimate": data.estimated_cost_toman,
        "updated": now_iso(),
    })
    db.commit()
    return {"ok": True, **get_video_settings(admin, db)}


@router.get("/api/admin/media-video-usage")
def get_video_usage(admin: User = Depends(admin_required), db: Session = Depends(get_db)):
    ensure_tables(db)
    summary = feature_usage_summary(db, "video_generate")
    rows = db.execute(text("""
        SELECT id,user_id,request_id,status,estimated_cost_toman,reported_cost_credits,created_at,updated_at
        FROM media_video_jobs ORDER BY id DESC LIMIT 100
    """)).mappings().all()
    return {"ok": True, **summary, "items": [dict(row) for row in rows]}


@router.post("/api/media/videos/generate", status_code=202)
async def generate_video(data: VideoGenerateInput, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.status != "active":
        raise HTTPException(403, "User is not active")

    ensure_tables(db)
    settings = video_feature(db)
    if not settings["enabled"]:
        raise HTTPException(403, "تولید ویدئو توسط مدیر غیرفعال است.")

    reservation = reserve_feature_usage(db, "video_generate", user.id)
    db.commit()
    provider_accepted = False
    try:
        submission = await bfl_video_client.submit(
            prompt=data.prompt.strip(),
            authorize=lambda: bool(settings["enabled"]),
            aspect_ratio=data.aspect_ratio,
            duration=data.duration,
            resolution=data.resolution,
            mode=data.mode,
            user=str(user.id),
        )
        provider_accepted = True
        result = db.execute(text("""
            INSERT INTO media_video_jobs(
                user_id,request_id,polling_url,prompt,status,reservation_id,
                estimated_cost_toman,reported_cost_credits,created_at,updated_at
            ) VALUES(:uid,:request,:polling,:prompt,:status,:reservation,:estimate,:credits,:created,:updated)
        """), {
            "uid": user.id,
            "request": submission.get("request_id"),
            "polling": submission["polling_url"],
            "prompt": data.prompt.strip(),
            "status": submission.get("status", "Processing"),
            "reservation": reservation["reservation_id"],
            "estimate": reservation["estimated_cost_toman"],
            "credits": submission.get("cost_credits"),
            "created": now_iso(),
            "updated": now_iso(),
        })
        db.commit()
        return {
            "ok": True,
            "job_id": int(result.lastrowid),
            "request_id": submission.get("request_id"),
            "status": submission.get("status", "Processing"),
            "estimated_cost_toman": reservation["estimated_cost_toman"],
            "message": "درخواست ثبت شد. برای بررسی نتیجه، وضعیت سفارش را پیگیری کن.",
        }
    except (BFLVideoError, ValueError) as exc:
        db.rollback()
        finish_feature_usage(
            db, reservation["reservation_id"], success=False,
            actual_cost_toman=reservation["estimated_cost_toman"] if provider_accepted else 0,
        )
        db.commit()
        raise HTTPException(502, str(exc)[:500]) from exc
    except Exception as exc:
        db.rollback()
        finish_feature_usage(
            db, reservation["reservation_id"], success=False,
            actual_cost_toman=reservation["estimated_cost_toman"] if provider_accepted else 0,
        )
        db.commit()
        raise HTTPException(502, "ارسال درخواست ویدئو ناموفق بود.") from exc


@router.get("/api/media/videos/{job_id}")
async def get_video_status(job_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.status != "active":
        raise HTTPException(403, "User is not active")
    ensure_tables(db)
    row = db.execute(text("""
        SELECT * FROM media_video_jobs WHERE id=:id AND user_id=:uid
    """), {"id": job_id, "uid": user.id}).mappings().first()
    if not row:
        raise HTTPException(404, "Video job not found")
    if row["status"] in {"Ready", "Failed"}:
        return {"ok": True, "job_id": job_id, "status": row["status"], "video_url": row["video_url"]}

    now = datetime.now(timezone.utc)
    last_polled = row["last_polled_at"]
    if last_polled:
        try:
            elapsed = (now - datetime.fromisoformat(last_polled)).total_seconds()
            if elapsed < 3:
                return {"ok": True, "job_id": job_id, "status": row["status"], "video_url": None, "retry_after_seconds": 3 - int(elapsed)}
        except ValueError:
            pass

    db.execute(text("UPDATE media_video_jobs SET last_polled_at=:time WHERE id=:id"), {"time": now.isoformat(), "id": job_id})
    db.commit()

    try:
        result = await bfl_video_client.poll(row["polling_url"])
        status = result.get("status", "Processing")
        video_url = result.get("video_url")
        if status == "Ready":
            parsed = urlparse(video_url or "")
            if parsed.scheme != "https" or not parsed.hostname:
                raise BFLVideoError("لینک ویدئوی خروجی معتبر نیست.")
            db.execute(text("""
                UPDATE media_video_jobs SET status='Ready',video_url=:url,
                    reported_cost_credits=:credits,updated_at=:updated WHERE id=:id
            """), {"url": video_url, "credits": result.get("cost_credits"), "updated": now_iso(), "id": job_id})
            finish_feature_usage(db, int(row["reservation_id"]), success=True,
                                 actual_cost_toman=int(row["estimated_cost_toman"]))
            db.commit()
            return {"ok": True, "job_id": job_id, "status": "Ready", "video_url": video_url}

        db.execute(text("UPDATE media_video_jobs SET status=:status,reported_cost_credits=:credits,updated_at=:updated WHERE id=:id"),
                   {"status": status, "credits": result.get("cost_credits"), "updated": now_iso(), "id": job_id})
        db.commit()
        return {"ok": True, "job_id": job_id, "status": status, "video_url": None}
    except BFLVideoError as exc:
        db.rollback()
        db.execute(text("UPDATE media_video_jobs SET status='Failed',updated_at=:updated WHERE id=:id"),
                   {"updated": now_iso(), "id": job_id})
        finish_feature_usage(db, int(row["reservation_id"]), success=False,
                             actual_cost_toman=int(row["estimated_cost_toman"]))
        db.commit()
        raise HTTPException(502, str(exc)[:500]) from exc
