from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import User, Plan, Subscription, UsageRecord, ChatSession, ChatMessage
from app.routers.auth import current_user
from app.services.ai_engine import generate_answer, AIEngineError

router = APIRouter(prefix="/api/chat", tags=["AI Chat"])

class ChatInput(BaseModel):
    message: str = Field(min_length=1, max_length=12000)
    conversation_id: int | None = None

@router.post("")
async def send_message(data: ChatInput, user: User = Depends(current_user), db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    subscription = db.scalar(select(Subscription).where(Subscription.user_id == user.id,
        Subscription.status == "active",
        (Subscription.expires_at.is_(None) | (Subscription.expires_at > datetime.now(timezone.utc).replace(tzinfo=None)))).order_by(Subscription.started_at.desc()))
    plan = db.get(Plan, subscription.plan_id) if subscription else None
    if plan is None:
        plan = db.scalar(select(Plan).where(Plan.code == "free", Plan.is_active.is_(True)))
    limit = int(plan.daily_message_limit or 50) if plan else 50
    used = db.scalar(select(func.count(UsageRecord.id)).where(UsageRecord.user_id == user.id, UsageRecord.created_at >= day_start, UsageRecord.modality == "text")) or 0
    if used >= limit:
        raise HTTPException(429, "سهمیه روزانه شما به پایان رسیده است.")
    session = None
    if data.conversation_id:
        session = db.scalar(select(ChatSession).where(ChatSession.id == data.conversation_id, ChatSession.user_id == user.id))
        if session is None:
            raise HTTPException(404, "Conversation not found")
    else:
        session = ChatSession(user_id=user.id, title=data.message.strip()[:70])
        db.add(session)
        db.flush()
    db.add(ChatMessage(session_id=session.id, role="user", content=data.message.strip()))
    try:
        result = await generate_answer(data.message, db=db)
    except AIEngineError as exc:
        db.rollback()
        raise HTTPException(503, str(exc)) from exc
    db.add(ChatMessage(session_id=session.id, role="assistant", content=result.answer, provider=result.provider, model=result.model))
    db.add(UsageRecord(user_id=user.id, provider=result.provider, model=result.model, modality="text", input_units=result.input_units, output_units=result.output_units))
    session.updated_at = now
    db.commit()
    return {"conversation_id": session.id, "answer": result.answer, "provider": result.provider, "model": result.model,
            "usage": {"daily_used": used + 1, "daily_limit": limit}}

@router.get("/history")
def history(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(ChatSession).where(ChatSession.user_id == user.id).order_by(ChatSession.updated_at.desc()).limit(100)).all()
    return {"items": [{"id": s.id, "title": s.title, "updated_at": s.updated_at.isoformat() if s.updated_at else None} for s in rows]}

@router.get("/history/{conversation_id}")
def conversation(conversation_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    session = db.scalar(select(ChatSession).where(ChatSession.id == conversation_id, ChatSession.user_id == user.id))
    if not session:
        raise HTTPException(404, "Conversation not found")
    return {"id": session.id, "title": session.title, "messages": [{"role": m.role, "content": m.content, "provider": m.provider, "created_at": m.created_at.isoformat() if m.created_at else None} for m in session.messages]}
