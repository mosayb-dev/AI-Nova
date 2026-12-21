import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from app.routers.auth import current_user
from app.services.media_budget import ensure_budget_tables

router = APIRouter(tags=["Automation"])
TRIGGERS = {"user_registered", "subscription_purchased", "marketplace_order_completed", "topup_approved"}
ACTIONS = {"send_telegram_message", "grant_loyalty_points", "admin_audit"}


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def ensure_tables(db):
    ensure_budget_tables(db)
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS automation_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            trigger_event TEXT NOT NULL,
            action_type TEXT NOT NULL,
            action_payload TEXT NOT NULL DEFAULT '{}',
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """))
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS automation_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rule_id INTEGER NOT NULL,
            event_key TEXT NOT NULL,
            user_id INTEGER,
            status TEXT NOT NULL DEFAULT 'completed',
            result TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE(rule_id,event_key)
        )
    """))
    db.commit()


def admin_required(user: User = Depends(current_user)):
    if user.status != "active" or user.role not in {"admin", "superadmin"}:
        raise HTTPException(403, "Admin access required")
    return user


class AutomationRuleInput(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    trigger_event: str = Field(pattern="^(user_registered|subscription_purchased|marketplace_order_completed|topup_approved)$")
    action_type: str = Field(pattern="^(send_telegram_message|grant_loyalty_points|admin_audit)$")
    action_payload: dict = Field(default_factory=dict)
    is_active: bool = True


def validate_action_payload(data: AutomationRuleInput):
    if data.action_type == "send_telegram_message":
        if not str(data.action_payload.get("message", "")).strip():
            raise HTTPException(422, "Telegram message text is required")
    elif data.action_type == "grant_loyalty_points":
        try:
            points = int(data.action_payload.get("points", 0))
        except (TypeError, ValueError):
            raise HTTPException(422, "Loyalty points must be a whole number")
        if not 1 <= points <= 1000000:
            raise HTTPException(422, "Loyalty points must be between 1 and 1,000,000")


def _rows(db):
    rows = db.execute(text("""
        SELECT r.*,COUNT(a.id) AS run_count,
               SUM(CASE WHEN a.status='failed' THEN 1 ELSE 0 END) AS failed_runs
        FROM automation_rules r LEFT JOIN automation_runs a ON a.rule_id=r.id
        GROUP BY r.id ORDER BY r.id DESC
    """)).mappings().all()
    return [{**dict(row), "action_payload": json.loads(row["action_payload"] or "{}")} for row in rows]


@router.get("/api/admin/automation/rules")
def list_rules(admin: User = Depends(admin_required), db: Session = Depends(get_db)):
    ensure_tables(db)
    return {"items": _rows(db), "triggers": sorted(TRIGGERS), "actions": sorted(ACTIONS)}


@router.post("/api/admin/automation/rules", status_code=201)
def create_rule(data: AutomationRuleInput, admin: User = Depends(admin_required), db: Session = Depends(get_db)):
    ensure_tables(db)
    validate_action_payload(data)
    result = db.execute(text("""
        INSERT INTO automation_rules(name,trigger_event,action_type,action_payload,is_active,created_at,updated_at)
        VALUES(:name,:trigger,:action,:payload,:active,:created,:updated)
    """), {"name": data.name.strip(), "trigger": data.trigger_event,
           "action": data.action_type, "payload": json.dumps(data.action_payload, ensure_ascii=False),
           "active": int(data.is_active), "created": now_iso(), "updated": now_iso()})
    db.commit()
    return {"ok": True, "id": int(result.lastrowid)}


@router.put("/api/admin/automation/rules/{rule_id}")
def update_rule(rule_id: int, data: AutomationRuleInput, admin: User = Depends(admin_required), db: Session = Depends(get_db)):
    ensure_tables(db)
    validate_action_payload(data)
    result = db.execute(text("""
        UPDATE automation_rules SET name=:name,trigger_event=:trigger,action_type=:action,
            action_payload=:payload,is_active=:active,updated_at=:updated WHERE id=:id
    """), {"id": rule_id, "name": data.name.strip(), "trigger": data.trigger_event,
           "action": data.action_type, "payload": json.dumps(data.action_payload, ensure_ascii=False),
           "active": int(data.is_active), "updated": now_iso()})
    if result.rowcount != 1:
        raise HTTPException(404, "Automation rule not found")
    db.commit()
    return {"ok": True, "id": rule_id}


@router.delete("/api/admin/automation/rules/{rule_id}")
def deactivate_rule(rule_id: int, admin: User = Depends(admin_required), db: Session = Depends(get_db)):
    ensure_tables(db)
    result = db.execute(text("UPDATE automation_rules SET is_active=0,updated_at=:updated WHERE id=:id"),
                        {"id": rule_id, "updated": now_iso()})
    if result.rowcount != 1:
        raise HTTPException(404, "Automation rule not found")
    db.commit()
    return {"ok": True, "is_active": False}


@router.get("/api/admin/automation/runs")
def list_runs(admin: User = Depends(admin_required), db: Session = Depends(get_db)):
    ensure_tables(db)
    rows = db.execute(text("""
        SELECT a.id,a.rule_id,r.name AS rule_name,a.event_key,a.user_id,a.status,a.result,a.created_at
        FROM automation_runs a JOIN automation_rules r ON r.id=a.rule_id
        ORDER BY a.id DESC LIMIT 200
    """)).mappings().all()
    return {"items": [dict(row) for row in rows]}
