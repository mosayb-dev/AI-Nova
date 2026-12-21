import os
import json
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text, select, inspect
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User, Plan, ProviderSetting
from app.routers.auth import current_user

router = APIRouter(prefix="/api/admin/management", tags=["Admin Management"])

PROVIDERS = {
    "openai": {"env": "OPENAI_API_KEY", "label": "OpenAI"},
    "gemini": {"env": "GEMINI_API_KEY", "label": "Google Gemini"},
    "groq": {"env": "GROQ_API_KEY", "label": "Groq"},
    "cloudflare": {"env": "CLOUDFLARE_API_TOKEN", "label": "Cloudflare"},
    "deepseek": {"env": "DEEPSEEK_API_KEY", "label": "DeepSeek"},
    "mistral": {"env": "MISTRAL_API_KEY", "label": "Mistral"},
    "cohere": {"env": "COHERE_API_KEY", "label": "Cohere"},
    "nvidia": {"env": "NVIDIA_API_KEY", "label": "NVIDIA"},
    "siliconflow": {"env": "SILICONFLOW_API_KEY", "label": "SiliconFlow"},
    "dashscope": {"env": "DASHSCOPE_API_KEY", "label": "DashScope"},
    "cerebras": {"env": "CEREBRAS_API_KEY", "label": "Cerebras"},
    "huggingface": {"env": "HUGGINGFACE_API_KEY", "label": "Hugging Face"},
    "openrouter": {"env": "OPENROUTER_API_KEY", "label": "OpenRouter"},
    "vercel": {"env": "VERCEL_AI_GATEWAY_API_KEY", "label": "Vercel AI Gateway"},
    "ollama": {"env": "OLLAMA_API_KEY", "label": "Ollama"},
    "bfl": {"env": "BFL_API_KEY", "label": "Black Forest Labs"},
}

PRIORITY = [
    "openai", "gemini", "groq", "cloudflare", "deepseek",
    "mistral", "cohere", "nvidia", "siliconflow", "dashscope",
    "cerebras", "huggingface", "openrouter", "vercel", "ollama", "bfl"
]

def admin(user: User = Depends(current_user)):
    if user.role != "admin" or user.status != "active":
        raise HTTPException(403, "Administrator access required")
    return user

def table_exists(db, name):
    return name in inspect(db.get_bind()).get_table_names()

def table_columns(db, name):
    if not table_exists(db, name):
        return set()
    return {c["name"] for c in inspect(db.get_bind()).get_columns(name)}

class ProviderUpdate(BaseModel):
    enabled: bool
    model: str = Field(min_length=1, max_length=200)
    priority: int | None = Field(default=None, ge=1, le=1000)

class BroadcastCreateInput(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    audience: str = Field(default="all", pattern="^(all|active_subscribers|no_subscription)$")


class PlanUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    price_toman: int = Field(ge=0)
    daily_message_limit: int = Field(ge=0)
    duration_days: int = Field(default=30, ge=1, le=3650)
    is_active: bool = True

class SettingUpdate(BaseModel):
    value: str = Field(max_length=10000)

class ReviewInput(BaseModel):
    decision: str
    description: Optional[str] = ""

@router.get("/overview")
def overview(db: Session = Depends(get_db), user=Depends(admin)):
    result = {"users": 0, "plans": 0, "providers": len(PROVIDERS),
              "wallets": 0, "transactions": 0, "orders": 0,
              "topups_pending": 0, "settlements_pending": 0}

    for model, key in [(User, "users"), (Plan, "plans")]:
        try:
            result[key] = db.query(model).count()
        except Exception:
            pass

    for table, key, where in [
        ("wallets", "wallets", ""),
        ("wallet_transactions", "transactions", ""),
        ("marketplace_orders", "orders", ""),
        ("wallet_topups", "topups_pending", " WHERE status='pending'"),
        ("seller_settlements", "settlements_pending", " WHERE status='pending'")
    ]:
        if table_exists(db, table):
            result[key] = db.execute(text(f"SELECT COUNT(*) FROM {table}{where}")).scalar() or 0
    return result

@router.get("/providers")
def list_providers(db: Session = Depends(get_db), user=Depends(admin)):
    from app.services.ai_engine import provider_catalog
    catalog = provider_catalog(db)
    items = []
    for item in catalog:
        provider = item["provider"]
        if provider not in PROVIDERS:
            continue
        items.append({
            "provider": provider,
            "name": item["name"],
            "configured": item["configured"],
            "ready": item["ready"],
            "enabled": item["enabled"],
            "model": item["model"],
            "priority": item["priority"],
        })
    return {"items": items, "priority": [item["provider"] for item in items]}

@router.put("/providers/{provider}")
def update_provider(provider: str, data: ProviderUpdate,
                    db: Session = Depends(get_db), user=Depends(admin)):
    provider = provider.lower()
    if provider not in PROVIDERS:
        raise HTTPException(404, "Unknown provider")

    from app.services.ai_engine import provider_catalog
    catalog_item = next((item for item in provider_catalog(db) if item["provider"] == provider), None)
    if data.enabled and (not catalog_item or not catalog_item["ready"]):
        raise HTTPException(400, "Provider credentials or required settings are not configured")

    row = db.scalar(select(ProviderSetting).where(ProviderSetting.provider == provider))
    if row is None:
        row = ProviderSetting(provider=provider, enabled=False, model=data.model)
        db.add(row)

    row.enabled = data.enabled
    row.model = data.model.strip()
    if data.priority is not None:
        row.priority = data.priority
    db.commit()

    return {"success": True, "provider": provider, "enabled": row.enabled, "model": row.model, "priority": row.priority}

@router.get("/plans")
def list_plans(db: Session = Depends(get_db), user=Depends(admin)):
    rows = db.scalars(select(Plan).order_by(Plan.id)).all()
    return {"items": [{
        "id": p.id,
        "code": p.code,
        "name": p.name,
        "description": p.description,
        "price_toman": p.price_toman,
        "daily_message_limit": p.daily_message_limit,
        "duration_days": p.duration_days,
        "is_active": p.is_active
    } for p in rows]}

@router.post("/plans")
def create_plan(data: PlanUpdate, db: Session = Depends(get_db), user=Depends(admin)):
    plan = Plan(
        code="custom-" + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f"),
        name=data.name,
        description=data.description,
        price_toman=data.price_toman,
        daily_message_limit=data.daily_message_limit,
        duration_days=data.duration_days,
        is_active=data.is_active
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)
    return {"success": True, "id": plan.id}

@router.put("/plans/{plan_id}")
def update_plan(plan_id: int, data: PlanUpdate,
                db: Session = Depends(get_db), user=Depends(admin)):
    plan = db.get(Plan, plan_id)
    if not plan:
        raise HTTPException(404, "Plan not found")
    for field, value in data.model_dump().items():
        setattr(plan, field, value)
    db.commit()
    return {"success": True, "id": plan.id}

@router.delete("/plans/{plan_id}")
def deactivate_plan(plan_id: int, db: Session = Depends(get_db), user=Depends(admin)):
    plan = db.get(Plan, plan_id)
    if not plan:
        raise HTTPException(404, "Plan not found")
    if plan.code == "free":
        raise HTTPException(400, "The base plan cannot be deleted")
    plan.is_active = False
    db.commit()
    return {"success": True, "id": plan.id, "is_active": False}


@router.get("/wallets")
def wallets(db: Session = Depends(get_db), user=Depends(admin),
            limit: int = Query(100, ge=1, le=500)):
    if not table_exists(db, "wallets"):
        return {"items": []}
    cols = table_columns(db, "wallets")
    required = {"id", "user_id", "balance_toman"}
    if not required.issubset(cols):
        raise HTTPException(500, "Wallet schema mismatch")
    rows = db.execute(text("""
        SELECT w.id, w.user_id, w.balance_toman,
               u.email, u.full_name
        FROM wallets w LEFT JOIN users u ON u.id=w.user_id
        ORDER BY w.id DESC LIMIT :limit
    """), {"limit": limit}).mappings().all()
    return {"items": [dict(r) for r in rows]}

@router.get("/transactions")
def transactions(db: Session = Depends(get_db), user=Depends(admin),
                 limit: int = Query(100, ge=1, le=500)):
    if not table_exists(db, "wallet_transactions"):
        return {"items": []}
    rows = db.execute(text("""
        SELECT id,user_id,amount_toman,transaction_type,status,
               reference,description,created_at
        FROM wallet_transactions ORDER BY id DESC LIMIT :limit
    """), {"limit": limit}).mappings().all()
    return {"items": [dict(r) for r in rows]}

@router.get("/topups")
def topups(db: Session = Depends(get_db), user=Depends(admin),
           limit: int = Query(100, ge=1, le=500)):
    if not table_exists(db, "wallet_topups"):
        return {"items": []}
    rows = db.execute(text("""
        SELECT id,user_id,amount_toman,receipt_url,status,created_at
        FROM wallet_topups ORDER BY id DESC LIMIT :limit
    """), {"limit": limit}).mappings().all()
    return {"items": [dict(r) for r in rows]}

@router.post("/topups/{topup_id}/review")
def review_topup(topup_id: int, data: ReviewInput,
                 db: Session = Depends(get_db), user=Depends(admin)):
    decision = data.decision.lower()
    if decision not in ("approved", "rejected"):
        raise HTTPException(400, "Decision must be approved or rejected")

    if not table_exists(db, "wallet_topups"):
        raise HTTPException(404, "Top-up table not found")

    try:
        row = db.execute(text("""
            SELECT id,user_id,amount_toman,status
            FROM wallet_topups WHERE id=:id
        """), {"id": topup_id}).mappings().first()

        if not row:
            raise HTTPException(404, "Top-up not found")
        if row["status"] != "pending":
            raise HTTPException(409, "Top-up already reviewed")
        if int(row["amount_toman"]) <= 0:
            raise HTTPException(400, "Invalid top-up amount")

        changed = db.execute(text("""
            UPDATE wallet_topups
            SET status=:status, reviewed_by=:admin,
                reviewed_at=CURRENT_TIMESTAMP
            WHERE id=:id AND status='pending'
        """), {"status": decision, "admin": user.id, "id": topup_id})

        if changed.rowcount != 1:
            raise HTTPException(409, "Top-up already processed")

        if decision == "approved":
            db.execute(text("""
                INSERT INTO wallets(user_id,balance_toman)
                VALUES(:uid,0)
                ON CONFLICT(user_id) DO NOTHING
            """), {"uid": row["user_id"]})

            wallet = db.execute(text("""
                SELECT id FROM wallets WHERE user_id=:uid
            """), {"uid": row["user_id"]}).scalar_one()

            db.execute(text("""
                UPDATE wallets SET balance_toman=balance_toman+:amount,
                    updated_at=CURRENT_TIMESTAMP WHERE id=:id
            """), {"amount": row["amount_toman"], "id": wallet})

            db.execute(text("""
                INSERT INTO wallet_transactions(
                    wallet_id,user_id,amount_toman,transaction_type,
                    status,reference,description
                ) VALUES(:wallet,:uid,:amount,'topup','completed',
                         :reference,:description)
            """), {
                "wallet": wallet,
                "uid": row["user_id"],
                "amount": row["amount_toman"],
                "reference": f"TOPUP-{topup_id}",
                "description": data.description or "Manual wallet top-up"
            })

        if decision == "approved":
            buyer = db.get(User, int(row["user_id"]))
            if buyer:
                from app.services.automation_service import emit_event
                emit_event(db, "topup_approved", buyer, f"TOPUP-APPROVED-{topup_id}",
                           {"amount": int(row["amount_toman"]), "topup_id": topup_id})
        db.commit()
        return {"success": True, "status": decision}
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise HTTPException(500, "Top-up review failed")

@router.get("/orders")
def orders(db: Session = Depends(get_db), user=Depends(admin),
           limit: int = Query(100, ge=1, le=500)):
    if not table_exists(db, "marketplace_orders"):
        return {"items": []}
    rows = db.execute(text("""
        SELECT * FROM marketplace_orders ORDER BY id DESC LIMIT :limit
    """), {"limit": limit}).mappings().all()
    return {"items": [dict(r) for r in rows]}

@router.get("/settlements")
def settlements(db: Session = Depends(get_db), user=Depends(admin),
                limit: int = Query(100, ge=1, le=500)):
    if not table_exists(db, "seller_settlements"):
        return {"items": []}
    rows = db.execute(text("""
        SELECT * FROM seller_settlements ORDER BY id DESC LIMIT :limit
    """), {"limit": limit}).mappings().all()
    return {"items": [dict(r) for r in rows]}

@router.post("/settlements/{settlement_id}/review")
def review_settlement(settlement_id: int, data: ReviewInput,
                      db: Session = Depends(get_db), user=Depends(admin)):
    decision = data.decision.lower()
    mapping = {"paid": "paid", "rejected": "rejected", "reject": "rejected"}
    if decision not in mapping:
        raise HTTPException(400, "Invalid settlement decision")

    if not table_exists(db, "seller_settlements"):
        raise HTTPException(404, "Settlement table not found")

    result = db.execute(text("""
        UPDATE seller_settlements
        SET status=:status, reviewed_by=:admin,
            reference=COALESCE(:reference,reference)
        WHERE id=:id AND status='pending'
    """), {
        "status": mapping[decision],
        "admin": user.id,
        "reference": data.description or None,
        "id": settlement_id
    })
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(404, "Settlement missing or already reviewed")
    db.commit()
    return {"success": True, "status": mapping[decision]}

@router.get("/audit")
def audit(db: Session = Depends(get_db), user=Depends(admin),
          limit: int = Query(100, ge=1, le=500)):
    if not table_exists(db, "admin_audit_logs"):
        return {"items": []}
    rows = db.execute(text("""
        SELECT * FROM admin_audit_logs ORDER BY id DESC LIMIT :limit
    """), {"limit": limit}).mappings().all()
    return {"items": [dict(r) for r in rows]}

@router.get("/broadcasts")
def list_broadcasts(db: Session = Depends(get_db), user=Depends(admin)):
    rows = db.execute(text("""
        SELECT id,message,audience,status,total_targets,sent_count,failed_count,created_at,completed_at
        FROM broadcasts ORDER BY id DESC LIMIT 50
    """)).mappings().all()
    return {"items": [dict(row) for row in rows]}


@router.post("/broadcasts", status_code=201)
def create_broadcast(data: BroadcastCreateInput, db: Session = Depends(get_db), user=Depends(admin)):
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    if data.audience == "all":
        target_rows = db.execute(text("SELECT telegram_id FROM users WHERE telegram_id IS NOT NULL AND status='active'" )).all()
    elif data.audience == "active_subscribers":
        target_rows = db.execute(text("""
            SELECT DISTINCT u.telegram_id FROM users u
            JOIN subscriptions s ON s.user_id=u.id
            WHERE u.telegram_id IS NOT NULL AND u.status='active'
              AND s.status='active' AND (s.expires_at IS NULL OR julianday(s.expires_at)>julianday('now'))
        """)).all()
    else:
        target_rows = db.execute(text("""
            SELECT u.telegram_id FROM users u
            WHERE u.telegram_id IS NOT NULL AND u.status='active'
              AND NOT EXISTS (
                SELECT 1 FROM subscriptions s WHERE s.user_id=u.id
                  AND s.status='active' AND (s.expires_at IS NULL OR julianday(s.expires_at)>julianday('now'))
              )
        """)).all()
    targets = sorted({int(row[0]) for row in target_rows})
    if not targets:
        raise HTTPException(400, "No Telegram users match the selected audience")
    result = db.execute(text("""
        INSERT INTO broadcasts(message,audience,status,total_targets,created_by,created_at)
        VALUES(:message,:audience,'queued',:total,:admin,:created)
    """), {"message": data.message.strip(), "audience": data.audience,
           "total": len(targets), "admin": user.id, "created": now})
    broadcast_id = int(result.lastrowid)
    db.execute(text("""
        INSERT INTO broadcast_deliveries(broadcast_id,telegram_id,status)
        VALUES(:broadcast,:telegram,'pending')
    """), [{"broadcast": broadcast_id, "telegram": telegram_id} for telegram_id in targets])
    db.commit()
    return {"ok": True, "id": broadcast_id, "total_targets": len(targets), "status": "queued"}


@router.get("/settings")
def settings(db: Session = Depends(get_db), user=Depends(admin)):
    if not table_exists(db, "platform_settings"):
        return {"items": []}
    rows = db.execute(text("""
        SELECT setting_key,setting_value,updated_at
        FROM platform_settings ORDER BY setting_key
    """)).mappings().all()
    return {"items": [dict(r) for r in rows]}

@router.put("/settings/{key}")
def update_setting(key: str, data: SettingUpdate,
                   db: Session = Depends(get_db), user=Depends(admin)):
    if not table_exists(db, "platform_settings"):
        raise HTTPException(404, "Settings table not found")
    db.execute(text("""
        INSERT INTO platform_settings(setting_key,setting_value,updated_by,updated_at)
        VALUES(:key,:value,:admin,CURRENT_TIMESTAMP)
        ON CONFLICT(setting_key) DO UPDATE SET
          setting_value=excluded.setting_value,
          updated_by=excluded.updated_by,
          updated_at=CURRENT_TIMESTAMP
    """), {"key": key, "value": data.value, "admin": user.id})
    db.commit()
    return {"success": True}
