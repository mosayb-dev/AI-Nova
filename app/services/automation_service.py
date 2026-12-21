import json
from collections import defaultdict
from datetime import datetime, timezone

from sqlalchemy import text

from app.services.media_budget import ensure_budget_tables


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def emit_event(db, event_name: str, user, event_key: str, context: dict | None = None):
    """Run enabled, idempotent platform automation rules for a business event."""
    ensure_budget_tables(db)
    enabled = db.execute(text("SELECT enabled FROM platform_feature_settings WHERE code='automation'")).scalar()
    if not enabled:
        return 0

    rules = db.execute(text("""
        SELECT id,name,action_type,action_payload
        FROM automation_rules
        WHERE trigger_event=:event AND is_active=1
        ORDER BY id
    """), {"event": event_name}).mappings().all()
    if not rules:
        return 0

    values = defaultdict(str)
    values.update({
        "name": getattr(user, "full_name", ""),
        "email": getattr(user, "email", ""),
        "user_id": getattr(user, "id", ""),
    })
    values.update(context or {})
    completed = 0

    for rule in rules:
        claimed = db.execute(text("""
            INSERT OR IGNORE INTO automation_runs(rule_id,event_key,user_id,status,result,created_at)
            VALUES(:rule,:event,:uid,'processing','',:created)
        """), {"rule": rule["id"], "event": event_key,
               "uid": getattr(user, "id", None), "created": now_iso()})
        if claimed.rowcount != 1:
            continue
        result_text = ""
        status = "completed"
        try:
            payload = json.loads(rule["action_payload"] or "{}")
            action = rule["action_type"]
            if action == "send_telegram_message":
                telegram_id = getattr(user, "telegram_id", None)
                if telegram_id:
                    message = str(payload.get("message", "")).format_map(values).strip()
                    if message:
                        db.execute(text("""
                            INSERT INTO telegram_outbox(telegram_id,message,status,created_at)
                            VALUES(:telegram,:message,'pending',:created)
                        """), {"telegram": telegram_id, "message": message[:4000], "created": now_iso()})
                        result_text = "Telegram message queued"
                else:
                    result_text = "User has no Telegram account"
            elif action == "grant_loyalty_points":
                points = max(0, min(int(payload.get("points", 0)), 1000000))
                if points:
                    reference = f"AUTO-{rule['id']}-{event_key}"[:180]
                    db.execute(text("""
                        INSERT OR IGNORE INTO loyalty_transactions(user_id,points,transaction_type,reference,description,created_at)
                        VALUES(:uid,:points,'automation_reward',:reference,:description,:created)
                    """), {"uid": user.id, "points": points, "reference": reference,
                           "description": str(payload.get("description", rule["name"]))[:500], "created": now_iso()})
                    result_text = f"Granted {points} loyalty points"
                else:
                    result_text = "No loyalty points configured"
            elif action == "admin_audit":
                db.execute(text("""
                    INSERT INTO admin_audit_logs(action,resource,resource_id,details,created_at)
                    VALUES(:action,'automation',:resource_id,:details,:created)
                """), {"action": f"automation:{rule['name']}", "resource_id": str(user.id),
                       "details": json.dumps(dict(context or {}), ensure_ascii=False)[:2000], "created": now_iso()})
                result_text = "Audit event recorded"
            else:
                raise ValueError("Unsupported automation action")
        except Exception as exc:
            status = "failed"
            result_text = type(exc).__name__

        db.execute(text("""
            UPDATE automation_runs SET status=:status,result=:result
            WHERE rule_id=:rule AND event_key=:event AND status='processing'
        """), {"rule": rule["id"], "event": event_key,
               "status": status, "result": result_text[:1000]})
        if status == "completed":
            completed += 1
    return completed
