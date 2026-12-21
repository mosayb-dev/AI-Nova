from io import BytesIO
from urllib.parse import quote
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, func, text
from sqlalchemy.orm import Session

from app.database import get_db
from app.routers.auth import current_user
from app.models import User, Plan, Subscription, UsageRecord
from app.services.media_service import (
    extract_document, create_document, MAX_FILE_SIZE
)
from app.services.ai_engine import generate_answer, configured_providers
from app.services.media_budget import (
    ensure_budget_tables,
    reserve_feature_usage,
    finish_feature_usage,
)

router = APIRouter(prefix="/api/media", tags=["Media and Documents"])


class DocumentCreateInput(BaseModel):
    title: str = Field(default="AI Nova Document", max_length=180)
    content: str = Field(min_length=1, max_length=200000)
    format: str = Field(pattern="^(pdf|docx|xlsx|pptx)$")


@router.post("/analyze")
async def analyze_document(
    file: UploadFile = File(...),
    user: User = Depends(current_user),
):
    if user.status != "active":
        raise HTTPException(status_code=403, detail="User is not active")

    filename = file.filename or "document"
    try:
        content = await file.read(MAX_FILE_SIZE + 1)
        if len(content) > MAX_FILE_SIZE:
            raise ValueError("File exceeds the 20 MB limit.")
        result = extract_document(filename, content)
        return {"ok": True, **result}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail="Could not read this document."
        ) from exc
    finally:
        await file.close()


@router.post("/analyze/ai")
async def analyze_document_with_ai(
    file: UploadFile = File(...),
    prompt: str = Form(default="Summarize this document and explain its key points."),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if user.status != "active":
        raise HTTPException(status_code=403, detail="User is not active")

    prompt = prompt.strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="A question is required.")
    if len(prompt) > 4000:
        raise HTTPException(status_code=400, detail="Question is too long.")

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

    subscription = db.scalar(
        select(Subscription)
        .where(
            Subscription.user_id == user.id,
            Subscription.status == "active",
            (Subscription.expires_at.is_(None) | (Subscription.expires_at > now)),
        )
        .order_by(Subscription.started_at.desc())
    )
    plan = db.get(Plan, subscription.plan_id) if subscription else None
    if plan is None:
        plan = db.scalar(
            select(Plan).where(
                Plan.code == "free",
                Plan.is_active.is_(True),
            )
        )

    daily_limit = int(plan.daily_message_limit or 50) if plan else 50
    used_today = db.scalar(
        select(func.count(UsageRecord.id)).where(
            UsageRecord.user_id == user.id,
            UsageRecord.created_at >= day_start,
            UsageRecord.modality == "file",
        )
    ) or 0

    if used_today >= daily_limit:
        raise HTTPException(
            status_code=429,
            detail="Daily file analysis limit reached.",
        )

    filename = file.filename or "document"
    try:
        content = await file.read(MAX_FILE_SIZE + 1)
        if len(content) > MAX_FILE_SIZE:
            raise ValueError("File exceeds the 20 MB limit.")
        extracted = extract_document(filename, content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail="Could not read this document.",
        ) from exc
    finally:
        await file.close()

    document_text = extracted["text"][:60000]
    message = (
        "You are analyzing a user-provided document.\n"
        "Answer the user's request using the document content. "
        "If the answer is not present, say so clearly. "
        "Do not invent facts.\n\n"
        f"User request:\n{prompt}\n\n"
        f"Document name: {extracted['filename']}\n"
        f"Document format: {extracted['format']}\n"
        f"Document content:\n{document_text}"
    )

    if not configured_providers(db):
        raise HTTPException(status_code=503, detail="هیچ Provider فعالی برای تحلیل فایل در دسترس نیست.")

    reservation = reserve_feature_usage(db, "document_analyze", user.id)
    db.commit()
    try:
        result = await generate_answer(message, db=db)
    except Exception as exc:
        db.rollback()
        finish_feature_usage(
            db,
            reservation["reservation_id"],
            success=False,
            actual_cost_toman=reservation["estimated_cost_toman"],
        )
        db.commit()
        raise HTTPException(
            status_code=503,
            detail="AI analysis is currently unavailable. Check enabled providers.",
        ) from exc

    record = UsageRecord(
        user_id=user.id,
        provider=result.provider,
        model=result.model,
        modality="file",
        input_units=result.input_units,
        output_units=result.output_units,
    )
    db.add(record)

    try:
        finish_feature_usage(
            db,
            reservation["reservation_id"],
            success=True,
            actual_cost_toman=reservation["estimated_cost_toman"],
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Could not save AI usage.",
        ) from exc

    return {
        "ok": True,
        "filename": extracted["filename"],
        "format": extracted["format"],
        "characters": extracted["characters"],
        "truncated": extracted["truncated"],
        "answer": result.answer,
        "provider": result.provider,
        "model": result.model,
        "usage": {
            "modality": "file",
            "daily_used": used_today + 1,
            "daily_limit": daily_limit,
            "input_units": result.input_units,
            "output_units": result.output_units,
        },
    }


@router.post("/create")
def create_file(
    data: DocumentCreateInput,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if user.status != "active":
        raise HTTPException(status_code=403, detail="User is not active")
    ensure_budget_tables(db)
    enabled = db.execute(text("""
        SELECT enabled FROM platform_feature_settings WHERE code='document_create'
    """)).scalar()
    if not enabled:
        raise HTTPException(status_code=403, detail="ساخت فایل توسط مدیر غیرفعال است.")

    try:
        content, mime, extension = create_document(
            data.title, data.content, data.format
        )
        filename = f"ainova_document.{extension}"
        headers = {
            "Content-Disposition": (
                f"attachment; filename*=UTF-8''{quote(filename)}"
            ),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        }
        return StreamingResponse(
            BytesIO(content),
            media_type=mime,
            headers=headers,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
