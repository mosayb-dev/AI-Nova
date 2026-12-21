from datetime import datetime, timezone, timedelta

import secrets

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, func, text
from sqlalchemy.orm import Session

from app.config import BOT_API_SECRET
from app.database import get_db
from app.models import User, Plan, Ticket, UsageRecord, Subscription
from app.schemas import BotEnsureInput, BotTicketInput, BotChatInput
from app.services.ai_engine import generate_answer, AIEngineError

router = APIRouter(prefix="/api/bot/v1", tags=["Telegram Bot"])


def verify_bot_secret(
    x_bot_secret: str | None = Header(default=None, alias="X-Bot-Secret")
):
    if not BOT_API_SECRET:
        raise HTTPException(
            status_code=503,
            detail="Bot API authentication is not configured"
        )

    if not x_bot_secret or not secrets.compare_digest(
        x_bot_secret, BOT_API_SECRET
    ):
        raise HTTPException(status_code=403, detail="Invalid bot credentials")


@router.post("/users/ensure", dependencies=[Depends(verify_bot_secret)])
def ensure_user(data: BotEnsureInput, db: Session = Depends(get_db)):
    user = db.scalar(
        select(User).where(User.telegram_id == data.telegram_id)
    )
    is_new_user = user is None

    if user is None:
        user = User(
            telegram_id=data.telegram_id,
            username=data.username,
            full_name=data.full_name.strip() or "Telegram User",
            referral_code="NOVA" + secrets.token_hex(4).upper(),
        )
        db.add(user)
    else:
        user.username = data.username
        if data.full_name.strip():
            user.full_name = data.full_name.strip()

    db.commit()
    db.refresh(user)
    if is_new_user:
        from app.services.automation_service import emit_event
        emit_event(db, "user_registered", user, f"USER-REGISTERED-{user.id}")
        db.commit()

    return {
        "id": user.id,
        "telegram_id": user.telegram_id,
        "full_name": user.full_name,
        "status": user.status,
        "referral_code": user.referral_code,
    }


@router.get(
    "/users/{telegram_id}",
    dependencies=[Depends(verify_bot_secret)]
)
def get_user(telegram_id: int, db: Session = Depends(get_db)):
    user = db.scalar(
        select(User).where(User.telegram_id == telegram_id)
    )

    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    subscription = db.scalar(select(Subscription).where(
        Subscription.user_id == user.id,
        Subscription.status == "active",
        (Subscription.expires_at.is_(None) | (Subscription.expires_at > datetime.now(timezone.utc).replace(tzinfo=None)))
    ).order_by(Subscription.started_at.desc()))
    plan = db.get(Plan, subscription.plan_id) if subscription else None
    if plan is None:
        plan = db.scalar(select(Plan).where(Plan.code == "free", Plan.is_active.is_(True)))
    today = datetime.now(timezone.utc).replace(tzinfo=None).replace(hour=0, minute=0, second=0, microsecond=0)
    used = db.scalar(select(func.count(UsageRecord.id)).where(
        UsageRecord.user_id == user.id, UsageRecord.created_at >= today,
        UsageRecord.modality == "text"
    )) or 0
    limit = int(plan.daily_message_limit or 50) if plan else 50
    from app.routers.billing import ensure_tables, ensure_wallet
    ensure_tables(db)
    wallet = ensure_wallet(db, user.id)
    return {
        "id": user.id,
        "telegram_id": user.telegram_id,
        "full_name": user.full_name,
        "status": user.status,
        "subscription_name": plan.name if plan else "رایگان",
        "subscription_expires_at": subscription.expires_at.isoformat() if subscription and subscription.expires_at else None,
        "credits": max(0, limit - used),
        "daily_limit": limit,
        "used_today": used,
        "wallet_balance_toman": int(wallet["balance_toman"]),
        "referral_code": user.referral_code,
    }


@router.get("/plans", dependencies=[Depends(verify_bot_secret)])
def get_plans(db: Session = Depends(get_db)):
    plans = db.scalars(
        select(Plan).where(Plan.is_active.is_(True)).order_by(Plan.price_toman)
    ).all()

    return {
        "plans": [
            {
                "id": plan.id,
                "code": plan.code,
                "name": plan.name,
                "description": plan.description,
                "price_toman": plan.price_toman,
                "daily_message_limit": plan.daily_message_limit,
                "duration_days": plan.duration_days
            }
            for plan in plans
        ]
    }


class BroadcastDeliveryInput(BaseModel):
    telegram_id: int = Field(gt=0)
    status: str = Field(pattern="^(sent|failed)$")
    error: str = Field(default="", max_length=500)


class BotWalletInput(BaseModel):
    telegram_id: int = Field(gt=0)


class BotTopupInput(BaseModel):
    telegram_id: int = Field(gt=0)
    amount_toman: int = Field(ge=1000, le=500000000)
    receipt_url: str = Field(min_length=10, max_length=1000)


class BotSubscribeInput(BaseModel):
    telegram_id: int = Field(gt=0)
    plan_id: int = Field(gt=0)


class BotOrderInput(BaseModel):
    telegram_id: int = Field(gt=0)
    product_id: int = Field(gt=0)
    quantity: int = Field(default=1, ge=1, le=100)
    buyer_note: str = Field(default="", max_length=2000)


def _bot_user(db: Session, telegram_id: int):
    user = db.scalar(select(User).where(User.telegram_id == telegram_id))
    if not user:
        raise HTTPException(404, "User not found")
    if user.status != "active":
        raise HTTPException(403, "User is not active")
    return user


@router.get("/wallet/{telegram_id}", dependencies=[Depends(verify_bot_secret)])
def get_wallet(telegram_id: int, db: Session = Depends(get_db)):
    from app.routers.billing import ensure_tables, ensure_wallet
    from app.services.referral_service import ensure_referral_tables
    user = _bot_user(db, telegram_id)
    ensure_tables(db)
    ensure_referral_tables(db)
    wallet = ensure_wallet(db, user.id)
    transactions = db.execute(text("""
        SELECT id,amount_toman,transaction_type,status,description,created_at
        FROM wallet_transactions WHERE user_id=:uid
        ORDER BY id DESC LIMIT 10
    """), {"uid": user.id}).mappings().all()
    points = db.execute(text("SELECT COALESCE(SUM(points),0) FROM loyalty_transactions WHERE user_id=:uid"),
                        {"uid": user.id}).scalar() or 0
    return {
        "balance_toman": int(wallet["balance_toman"]),
        "referral_code": user.referral_code,
        "loyalty_points": int(points),
        "transactions": [dict(row) for row in transactions],
    }


@router.post("/topups", status_code=201, dependencies=[Depends(verify_bot_secret)])
def create_topup(data: BotTopupInput, db: Session = Depends(get_db)):
    from app.routers.billing import ensure_tables
    user = _bot_user(db, data.telegram_id)
    ensure_tables(db)
    receipt = data.receipt_url.strip()
    if not receipt.startswith(("https://", "http://")):
        raise HTTPException(422, "Receipt URL must use HTTP or HTTPS")
    result = db.execute(text("""
        INSERT INTO wallet_topups(user_id,amount_toman,receipt_url,status,created_at)
        VALUES(:uid,:amount,:receipt,'pending',CURRENT_TIMESTAMP)
    """), {"uid": user.id, "amount": data.amount_toman, "receipt": receipt})
    db.commit()
    return {"ok": True, "topup_id": int(result.lastrowid), "status": "pending"}


@router.post("/subscribe", dependencies=[Depends(verify_bot_secret)])
def subscribe(data: BotSubscribeInput, db: Session = Depends(get_db)):
    from datetime import timedelta
    from app.routers.billing import ensure_tables, ensure_wallet
    user = _bot_user(db, data.telegram_id)
    ensure_tables(db)
    plan = db.get(Plan, data.plan_id)
    if not plan or not plan.is_active:
        raise HTTPException(404, "Plan not found")
    if int(plan.price_toman or 0) <= 0:
        raise HTTPException(400, "This plan does not require purchase")
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    active = db.scalar(select(Subscription).where(
        Subscription.user_id == user.id,
        Subscription.status == "active",
        (Subscription.expires_at.is_(None) | (Subscription.expires_at > now))
    ).order_by(Subscription.started_at.desc()))
    if active:
        raise HTTPException(409, "An active subscription already exists")
    wallet = ensure_wallet(db, user.id)
    debit = db.execute(text("""
        UPDATE wallets SET balance_toman=balance_toman-:amount,updated_at=CURRENT_TIMESTAMP
        WHERE id=:id AND balance_toman>=:amount
    """), {"amount": int(plan.price_toman), "id": wallet["id"]})
    if debit.rowcount != 1:
        db.rollback()
        raise HTTPException(402, "Insufficient wallet balance")
    expires = now + timedelta(days=max(1, int(plan.duration_days or 30)))
    subscription = Subscription(
        user_id=user.id, plan_id=plan.id, status="active",
        started_at=now, expires_at=expires, amount_paid=int(plan.price_toman),
        created_at=now,
    )
    db.add(subscription)
    db.flush()
    db.execute(text("""
        INSERT INTO wallet_transactions(wallet_id,user_id,amount_toman,transaction_type,status,reference,description)
        VALUES(:wallet,:uid,:amount,'subscription','completed',:reference,:description)
    """), {"wallet": wallet["id"], "uid": user.id, "amount": -int(plan.price_toman),
           "reference": f"BOT-SUB-{subscription.id}", "description": f"Subscription purchase: {plan.name}"})
    from app.services.referral_service import award_purchase_rewards
    award_purchase_rewards(db, user, int(plan.price_toman), f"BOT-SUB-{subscription.id}",
                           description=f"Bot subscription: {plan.name}")
    from app.services.automation_service import emit_event
    emit_event(db, "subscription_purchased", user, f"BOT-SUB-{subscription.id}",
               {"amount": int(plan.price_toman), "plan": plan.name})
    db.commit()
    return {"ok": True, "subscription_id": subscription.id, "plan": plan.name, "expires_at": expires.isoformat()}


@router.get("/marketplace/products", dependencies=[Depends(verify_bot_secret)])
def get_marketplace_products(db: Session = Depends(get_db)):
    from app.routers.marketplace import list_products
    return list_products(category=None, q=None, limit=100, db=db)


@router.post("/marketplace/orders", status_code=201, dependencies=[Depends(verify_bot_secret)])
def create_marketplace_order(data: BotOrderInput, db: Session = Depends(get_db)):
    from app.routers.marketplace import create_order, OrderCreateInput
    user = _bot_user(db, data.telegram_id)
    return create_order(
        OrderCreateInput(product_id=data.product_id, quantity=data.quantity, buyer_note=data.buyer_note),
        user=user,
        db=db,
    )


@router.get("/marketplace/orders/{telegram_id}", dependencies=[Depends(verify_bot_secret)])
def get_marketplace_orders(telegram_id: int, db: Session = Depends(get_db)):
    from app.routers.marketplace import my_orders
    user = _bot_user(db, telegram_id)
    return my_orders(user=user, db=db)


@router.get("/outbox/pending", dependencies=[Depends(verify_bot_secret)])
def pending_outbox(db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc).isoformat()
    stale = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    db.execute(text("""
        UPDATE telegram_outbox SET status='pending',locked_at=NULL
        WHERE status='sending' AND locked_at IS NOT NULL AND locked_at<:stale
    """), {"stale": stale})
    rows = db.execute(text("""
        SELECT id,telegram_id,message FROM telegram_outbox
        WHERE status='pending' ORDER BY id LIMIT 20
    """)).mappings().all()
    if not rows:
        db.commit()
        return {"items": []}
    ids = [int(row["id"]) for row in rows]
    placeholders = ",".join(str(item) for item in ids)
    db.execute(text(f"""
        UPDATE telegram_outbox SET status='sending',attempts=attempts+1,locked_at=:now
        WHERE id IN ({placeholders}) AND status='pending'
    """), {"now": now})
    db.commit()
    return {"items": [dict(row) for row in rows]}


@router.post("/outbox/{message_id}/ack", dependencies=[Depends(verify_bot_secret)])
def acknowledge_outbox(
    message_id: int,
    data: BroadcastDeliveryInput,
    db: Session = Depends(get_db),
):
    result = db.execute(text("""
        UPDATE telegram_outbox SET status=:status,error=:error,
            sent_at=CASE WHEN :status='sent' THEN CURRENT_TIMESTAMP ELSE NULL END,
            locked_at=NULL
        WHERE id=:id AND telegram_id=:telegram AND status='sending'
    """), {"status": data.status, "error": data.error[:500],
           "id": message_id, "telegram": data.telegram_id})
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(404, "Outbox message not found")
    db.commit()
    return {"ok": True, "status": data.status}


@router.get("/broadcasts/pending", dependencies=[Depends(verify_bot_secret)])
def pending_broadcasts(db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc).isoformat()
    stale = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    db.execute(text("""
        UPDATE broadcast_deliveries SET status='pending',locked_at=NULL
        WHERE status='sending' AND locked_at IS NOT NULL AND locked_at<:stale
    """), {"stale": stale})
    broadcast = db.execute(text("""
        SELECT b.id,b.message FROM broadcasts b
        WHERE b.status IN ('queued','sending')
          AND EXISTS(SELECT 1 FROM broadcast_deliveries d WHERE d.broadcast_id=b.id AND d.status='pending')
        ORDER BY b.id LIMIT 1
    """)).mappings().first()
    if not broadcast:
        db.commit()
        return {"items": []}
    rows = db.execute(text("""
        SELECT id,telegram_id FROM broadcast_deliveries
        WHERE broadcast_id=:id AND status='pending'
        ORDER BY id LIMIT 20
    """), {"id": broadcast["id"]}).mappings().all()
    if not rows:
        db.commit()
        return {"items": []}
    ids = [int(row["id"]) for row in rows]
    placeholders = ",".join(str(item) for item in ids)
    db.execute(text(f"""
        UPDATE broadcast_deliveries SET status='sending',attempts=attempts+1,locked_at=:now
        WHERE id IN ({placeholders}) AND status='pending'
    """), {"now": now})
    db.execute(text("UPDATE broadcasts SET status='sending',started_at=COALESCE(started_at,:now) WHERE id=:id"),
               {"now": now, "id": broadcast["id"]})
    db.commit()
    return {"items": [{
        "broadcast_id": int(broadcast["id"]),
        "telegram_id": int(row["telegram_id"]),
        "delivery_id": int(row["id"]),
        "message": broadcast["message"],
    } for row in rows]}


@router.post("/broadcasts/{broadcast_id}/delivery", dependencies=[Depends(verify_bot_secret)])
def acknowledge_broadcast_delivery(
    broadcast_id: int,
    data: BroadcastDeliveryInput,
    db: Session = Depends(get_db),
):
    result = db.execute(text("""
        UPDATE broadcast_deliveries
        SET status=:status,error=:error,sent_at=CASE WHEN :status='sent' THEN CURRENT_TIMESTAMP ELSE NULL END,locked_at=NULL
        WHERE broadcast_id=:broadcast AND telegram_id=:telegram AND status='sending'
    """), {"status": data.status, "error": data.error[:500],
           "broadcast": broadcast_id, "telegram": data.telegram_id})
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(404, "Pending broadcast delivery not found")
    counts = db.execute(text("""
        SELECT SUM(CASE WHEN status='sent' THEN 1 ELSE 0 END) AS sent,
               SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS failed,
               SUM(CASE WHEN status IN ('pending','sending') THEN 1 ELSE 0 END) AS remaining
        FROM broadcast_deliveries WHERE broadcast_id=:id
    """), {"id": broadcast_id}).mappings().one()
    status = "sending" if counts["remaining"] else ("completed_with_errors" if counts["failed"] else "completed")
    db.execute(text("""
        UPDATE broadcasts SET sent_count=:sent,failed_count=:failed,status=:status,
            completed_at=CASE WHEN :remaining=0 THEN CURRENT_TIMESTAMP ELSE completed_at END
        WHERE id=:id
    """), {"sent": int(counts["sent"] or 0), "failed": int(counts["failed"] or 0),
           "status": status, "remaining": int(counts["remaining"] or 0), "id": broadcast_id})
    db.commit()
    return {"ok": True, "status": status, "sent": int(counts["sent"] or 0), "failed": int(counts["failed"] or 0)}


@router.post("/tickets", status_code=201, dependencies=[Depends(verify_bot_secret)])
def create_ticket(data: BotTicketInput, db: Session = Depends(get_db)):
    user = db.scalar(
        select(User).where(User.telegram_id == data.telegram_id)
    )

    if user is None:
        raise HTTPException(status_code=404, detail="User not found")

    ticket = Ticket(
        user_id=user.id,
        message=data.message.strip()
    )
    db.add(ticket)
    db.commit()
    db.refresh(ticket)

    return {
        "ticket_id": ticket.id,
        "status": ticket.status,
        "message": "Ticket created successfully"
    }


@router.post("/chat", dependencies=[Depends(verify_bot_secret)])
async def chat(data: BotChatInput, db: Session = Depends(get_db)):
    user = db.scalar(
        select(User).where(User.telegram_id == data.telegram_id)
    )

    if user is None:
        raise HTTPException(status_code=404, detail="User not found")

    if user.status != "active":
        raise HTTPException(status_code=403, detail="User is not active")

    # Use UTC without tzinfo for compatibility with SQLite DateTime columns.
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

    subscription = db.scalar(
        select(Subscription)
        .where(
            Subscription.user_id == user.id,
            Subscription.status == "active",
            (Subscription.expires_at.is_(None) | (Subscription.expires_at > now))
        )
        .order_by(Subscription.started_at.desc())
    )

    plan = None
    if subscription is not None:
        plan = db.get(Plan, subscription.plan_id)

    if plan is None:
        plan = db.scalar(
            select(Plan).where(
                Plan.code == "free",
                Plan.is_active.is_(True)
            )
        )

    daily_limit = int(plan.daily_message_limit or 50) if plan else 50

    used_today = db.scalar(
        select(func.count(UsageRecord.id)).where(
            UsageRecord.user_id == user.id,
            UsageRecord.created_at >= day_start,
            UsageRecord.modality == "text"
        )
    ) or 0

    if used_today >= daily_limit:
        raise HTTPException(
            status_code=429,
            detail="Daily message limit reached"
        )

    try:
        result = await generate_answer(data.message, db=db)
    except AIEngineError as exc:
        raise HTTPException(
            status_code=503,
            detail=str(exc)
        ) from exc

    record = UsageRecord(
        user_id=user.id,
        provider=result.provider,
        model=result.model,
        modality="text",
        input_units=result.input_units,
        output_units=result.output_units,
    )

    db.add(record)

    try:
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Could not save AI usage"
        ) from exc

    return {
        "answer": result.answer,
        "provider": result.provider,
        "model": result.model,
        "usage": {
            "input_units": result.input_units,
            "output_units": result.output_units,
            "daily_used": used_today + 1,
            "daily_limit": daily_limit,
        },
    }
