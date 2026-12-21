from datetime import datetime, timezone, timedelta
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select, func, desc, text, inspect
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import User, Plan, Ticket, UsageRecord, Subscription, ProviderSetting
from app.routers.auth import current_user
from app.services.ai_engine import provider_catalog

router = APIRouter(prefix="/api/admin", tags=["Admin"])


def admin_user(user: User = Depends(current_user)):
    if user.role != "admin" or user.status != "active":
        raise HTTPException(
            status_code=403,
            detail="Active administrator access required"
        )
    return user


class UserStatusInput(BaseModel):
    status: str = Field(pattern="^(active|suspended)$")

class PlanInput(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    description: str = Field(default="", max_length=2000)
    price_toman: int = Field(ge=0, le=2_000_000_000)
    daily_message_limit: int = Field(ge=0, le=1_000_000)
    duration_days: int = Field(default=30, ge=1, le=3650)
    is_active: bool = True

class ProviderInput(BaseModel):
    enabled: bool
    model: str = Field(default="", max_length=160)
    priority: int | None = Field(default=None, ge=1, le=1000)

class TicketInput(BaseModel):
    status: str = Field(pattern="^(open|in_progress|closed)$")
    admin_reply: str = Field(default="", max_length=5000)


@router.get("/providers/health")
def provider_health(
    limit: int = Query(default=100, ge=1, le=500),
    admin: User = Depends(admin_user),
    db: Session = Depends(get_db),
):
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS provider_health_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider TEXT NOT NULL,
            model TEXT NOT NULL DEFAULT '',
            event_type TEXT NOT NULL,
            error_type TEXT NOT NULL DEFAULT '',
            message TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
    """))
    rows = db.execute(text("""
        SELECT id,provider,model,event_type,error_type,message,created_at
        FROM provider_health_events ORDER BY id DESC LIMIT :limit
    """), {"limit": limit}).mappings().all()
    summary = db.execute(text("""
        SELECT provider,
               SUM(CASE WHEN event_type='failure' THEN 1 ELSE 0 END) AS failures,
               SUM(CASE WHEN event_type='success' THEN 1 ELSE 0 END) AS successes
        FROM provider_health_events
        WHERE created_at >= :since GROUP BY provider ORDER BY failures DESC
    """), {"since": (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()}).mappings().all()
    db.commit()
    return {"items": [dict(row) for row in rows], "summary": [dict(row) for row in summary]}


@router.get("/overview")
def overview(_: User = Depends(admin_user), db: Session = Depends(get_db)):
    today = datetime.now(timezone.utc).replace(tzinfo=None).replace(hour=0, minute=0, second=0, microsecond=0)
    total_users = db.scalar(select(func.count(User.id))) or 0
    active_users = db.scalar(select(func.count(User.id)).where(User.status == "active")) or 0
    today_users = db.scalar(select(func.count(User.id)).where(User.created_at >= today)) or 0
    today_requests = db.scalar(select(func.count(UsageRecord.id)).where(UsageRecord.created_at >= today)) or 0
    total_requests = db.scalar(select(func.count(UsageRecord.id))) or 0
    open_tickets = db.scalar(select(func.count(Ticket.id)).where(Ticket.status != "closed")) or 0
    providers = provider_catalog(db)
    usage = db.execute(select(UsageRecord.provider, func.count(UsageRecord.id)).group_by(UsageRecord.provider)).all()
    start_day = today - timedelta(days=13)
    day_labels = [(start_day + timedelta(days=index)).date().isoformat() for index in range(14)]
    user_rows = db.execute(
        select(func.date(User.created_at), func.count(User.id))
        .where(User.created_at >= start_day)
        .group_by(func.date(User.created_at))
    ).all()
    request_rows = db.execute(
        select(func.date(UsageRecord.created_at), func.count(UsageRecord.id))
        .where(UsageRecord.created_at >= start_day)
        .group_by(func.date(UsageRecord.created_at))
    ).all()
    subscription_rows = db.execute(
        select(func.date(Subscription.started_at), func.count(Subscription.id))
        .where(Subscription.started_at >= start_day)
        .group_by(func.date(Subscription.started_at))
    ).all()
    user_counts = {str(day): int(count) for day, count in user_rows}
    request_counts = {str(day): int(count) for day, count in request_rows}
    subscription_counts = {str(day): int(count) for day, count in subscription_rows}
    revenue_counts = {}
    if "wallet_transactions" in inspect(db.get_bind()).get_table_names():
        revenue_rows = db.execute(text("""
            SELECT substr(created_at,1,10) AS day,
                   COALESCE(SUM(-amount_toman),0) AS revenue
            FROM wallet_transactions
            WHERE status='completed'
              AND transaction_type IN ('subscription','marketplace_purchase','marketplace_refund')
              AND substr(created_at,1,10)>=:start_day
            GROUP BY substr(created_at,1,10)
        """), {"start_day": day_labels[0]}).mappings().all()
        revenue_counts = {str(row["day"]): int(row["revenue"] or 0) for row in revenue_rows}
    growth = [{
        "date": day,
        "new_users": user_counts.get(day, 0),
        "requests": request_counts.get(day, 0),
        "subscriptions": subscription_counts.get(day, 0),
        "revenue_toman": revenue_counts.get(day, 0),
    } for day in day_labels]
    return {"users": total_users, "active_users": active_users, "new_users_today": today_users,
            "requests_today": today_requests, "requests_total": total_requests,
            "open_tickets": open_tickets, "providers": providers,
            "usage_by_provider": [{"provider": p, "count": n} for p, n in usage],
            "growth": growth}


@router.get("/users")
def users(_: User = Depends(admin_user), db: Session = Depends(get_db), q: str = "", page: int = Query(1, ge=1), limit: int = Query(25, ge=1, le=100)):
    stmt = select(User).order_by(desc(User.created_at))
    if q.strip():
        term = f"%{q.strip()}%"
        stmt = stmt.where((User.email.ilike(term)) | (User.full_name.ilike(term)) | (User.username.ilike(term)))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.offset((page - 1) * limit).limit(limit)).all()
    return {"total": total, "page": page, "items": [{"id": u.id, "name": u.full_name, "email": u.email,
            "username": u.username, "telegram_id": u.telegram_id, "status": u.status, "role": u.role,
            "created_at": u.created_at.isoformat() if u.created_at else None} for u in rows]}


@router.patch("/users/{user_id}/status")
def set_user_status(user_id: int, data: UserStatusInput, _: User = Depends(admin_user), db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    if user.role == "admin":
        raise HTTPException(400, "Admin accounts cannot be suspended here")
    user.status = data.status
    db.commit()
    return {"ok": True, "user_id": user.id, "status": user.status}


@router.get("/plans")
def plans(_: User = Depends(admin_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(Plan).order_by(Plan.price_toman)).all()
    return {"items": [{"id": p.id, "code": p.code, "name": p.name, "description": p.description,
        "price_toman": p.price_toman, "daily_message_limit": p.daily_message_limit,
        "duration_days": p.duration_days, "is_active": p.is_active} for p in rows]}


@router.patch("/plans/{plan_id}")
def update_plan(plan_id: int, data: PlanInput, _: User = Depends(admin_user), db: Session = Depends(get_db)):
    plan = db.get(Plan, plan_id)
    if not plan:
        raise HTTPException(404, "Plan not found")
    for key, value in data.model_dump().items():
        setattr(plan, key, value)
    db.commit()
    return {"ok": True, "id": plan.id}


@router.get("/providers")
def providers(_: User = Depends(admin_user), db: Session = Depends(get_db)):
    catalog = provider_catalog(db)
    return {
        "items": [
            item for item in catalog
            if item.get("modality") != "image_video"
        ]
    }


@router.put("/providers/{provider}")
def update_provider(
    provider: str,
    data: ProviderInput,
    _: User = Depends(admin_user),
    db: Session = Depends(get_db)
):
    provider = provider.strip().lower()
    catalog = {
        item["provider"]: item
        for item in provider_catalog(db)
        if item.get("modality") != "image_video"
    }

    if provider not in catalog:
        raise HTTPException(404, "Unknown provider")

    item = catalog[provider]

    if data.enabled and not item.get("ready"):
        raise HTTPException(
            400,
            "Provider credentials or required server settings are not configured."
        )

    model = data.model.strip()
    if not model:
        raise HTTPException(422, "Model name cannot be empty.")

    row = db.scalar(
        select(ProviderSetting).where(
            ProviderSetting.provider == provider
        )
    )

    if row is None:
        row = ProviderSetting(
            provider=provider,
            enabled=False,
            model=model
        )
        db.add(row)

    row.enabled = data.enabled
    row.model = model
    row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)

    db.commit()
    db.refresh(row)

    return {
        "ok": True,
        "provider": provider,
        "enabled": bool(row.enabled),
        "model": row.model
    }


@router.get("/usage")
def usage(_: User = Depends(admin_user), db: Session = Depends(get_db), days: int = Query(7, ge=1, le=90)):
    since = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)
    rows = db.execute(select(UsageRecord, User).join(User, User.id == UsageRecord.user_id)
        .where(UsageRecord.created_at >= since).order_by(desc(UsageRecord.created_at)).limit(500)).all()
    return {"items": [{"id": r.id, "user": u.full_name or u.email or f"User #{u.id}", "provider": r.provider,
        "model": r.model, "input_units": r.input_units, "output_units": r.output_units,
        "created_at": r.created_at.isoformat() if r.created_at else None} for r, u in rows]}


@router.get("/tickets")
def tickets(_: User = Depends(admin_user), db: Session = Depends(get_db), status: str = ""):
    stmt = select(Ticket, User).join(User, User.id == Ticket.user_id).order_by(desc(Ticket.created_at))
    if status in {"open", "in_progress", "closed"}:
        stmt = stmt.where(Ticket.status == status)
    rows = db.execute(stmt.limit(300)).all()
    return {"items": [{"id": t.id, "user": u.full_name or u.email or f"User #{u.id}", "message": t.message,
        "status": t.status, "admin_reply": t.admin_reply or "", "created_at": t.created_at.isoformat() if t.created_at else None} for t, u in rows]}


@router.patch("/tickets/{ticket_id}")
def update_ticket(ticket_id: int, data: TicketInput, _: User = Depends(admin_user), db: Session = Depends(get_db)):
    ticket = db.get(Ticket, ticket_id)
    if not ticket:
        raise HTTPException(404, "Ticket not found")
    ticket.status = data.status
    ticket.admin_reply = data.admin_reply.strip() or None
    ticket.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.commit()
    return {"ok": True, "id": ticket.id}
