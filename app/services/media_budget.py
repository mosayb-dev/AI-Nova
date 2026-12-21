from datetime import datetime, timezone
from sqlalchemy import text
from fastapi import HTTPException


FEATURES = {
    "image_generate": "Image generation",
    "image_edit": "Image editing",
    "image_vision": "Image analysis",
    "video_generate": "Video generation",
    "document_analyze": "Document analysis",
    "document_create": "Document creation",
    "ai_agents": "AI agents",
    "automation": "Automation workflows",
}


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def ensure_budget_tables(db):
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS platform_feature_settings (
            code TEXT PRIMARY KEY,
            enabled INTEGER NOT NULL DEFAULT 0,
            daily_limit INTEGER NOT NULL DEFAULT 10,
            monthly_budget_toman INTEGER NOT NULL DEFAULT 0,
            estimated_cost_toman INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """))

    columns = {
        row[1]
        for row in db.execute(
            text("PRAGMA table_info(platform_feature_settings)")
        ).all()
    }

    if "estimated_cost_toman" not in columns:
        db.execute(text("""
            ALTER TABLE platform_feature_settings
            ADD COLUMN estimated_cost_toman INTEGER NOT NULL DEFAULT 0
        """))

    db.execute(text("""
        CREATE TABLE IF NOT EXISTS platform_feature_usage (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            feature_code TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            status TEXT NOT NULL,
            estimated_cost_toman INTEGER NOT NULL DEFAULT 0,
            actual_cost_toman INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            finished_at TEXT
        )
    """))

    db.execute(text("""
        CREATE INDEX IF NOT EXISTS ix_feature_usage_user_day
        ON platform_feature_usage(feature_code, user_id, created_at)
    """))

    db.execute(text("""
        CREATE INDEX IF NOT EXISTS ix_feature_usage_month
        ON platform_feature_usage(feature_code, created_at)
    """))

    for code in FEATURES:
        db.execute(text("""
            INSERT OR IGNORE INTO platform_feature_settings
            (code, enabled, daily_limit, monthly_budget_toman,
             estimated_cost_toman)
            VALUES (:code, 0, 10, 0, 0)
        """), {"code": code})


def reserve_feature_usage(db, feature_code, user_id):
    """
    Reserve one daily request and its estimated cost before calling
    a paid provider. Caller must commit the transaction before the
    external API request.
    """
    if feature_code not in FEATURES:
        raise HTTPException(400, "Unknown feature.")

    ensure_budget_tables(db)
    # Serialize budget reservations before reading totals.
    db.execute(text("UPDATE platform_feature_settings SET updated_at=updated_at WHERE code=:code"), {"code": feature_code})

    settings = db.execute(text("""
        SELECT enabled, daily_limit, monthly_budget_toman,
               estimated_cost_toman
        FROM platform_feature_settings
        WHERE code=:code
    """), {"code": feature_code}).mappings().first()

    if not settings or not settings["enabled"]:
        raise HTTPException(403, "این قابلیت توسط مدیر غیرفعال است.")

    now = datetime.now(timezone.utc)
    today = now.date().isoformat()
    month = now.strftime("%Y-%m")

    daily_count = db.execute(text("""
        SELECT COUNT(*)
        FROM platform_feature_usage
        WHERE feature_code=:feature
          AND user_id=:uid
          AND substr(created_at, 1, 10)=:today
    """), {
        "feature": feature_code,
        "uid": user_id,
        "today": today,
    }).scalar() or 0

    if daily_count >= int(settings["daily_limit"]):
        raise HTTPException(429, "سهمیه روزانه این قابلیت تمام شده است.")

    budget = int(settings["monthly_budget_toman"] or 0)
    estimate = int(settings["estimated_cost_toman"] or 0)

    if budget > 0 and estimate <= 0:
        raise HTTPException(
            503,
            "برای فعال‌سازی سقف بودجه، هزینه تخمینی هر درخواست باید توسط مدیر تعیین شود."
        )

    if budget > 0:
        monthly_total = db.execute(text("""
            SELECT COALESCE(SUM(actual_cost_toman), 0)
                 + COALESCE(SUM(
                     CASE WHEN status='reserved'
                          THEN estimated_cost_toman ELSE 0 END
                   ), 0)
            FROM platform_feature_usage
            WHERE feature_code=:feature
              AND substr(created_at, 1, 7)=:month
        """), {
            "feature": feature_code,
            "month": month,
        }).scalar() or 0

        if int(monthly_total) + estimate > budget:
            raise HTTPException(
                429,
                "بودجه ماهانه این قابلیت کافی نیست."
            )

    result = db.execute(text("""
        INSERT INTO platform_feature_usage
        (feature_code, user_id, status, estimated_cost_toman,
         actual_cost_toman, created_at)
        VALUES (:feature, :uid, 'reserved', :estimate, 0, :created)
    """), {
        "feature": feature_code,
        "uid": user_id,
        "estimate": estimate,
        "created": now.isoformat(),
    })

    reservation_id = result.lastrowid

    return {
        "reservation_id": reservation_id,
        "feature": feature_code,
        "estimated_cost_toman": estimate,
        "daily_used": daily_count + 1,
        "daily_limit": int(settings["daily_limit"]),
    }


def finish_feature_usage(
    db,
    reservation_id,
    success,
    actual_cost_toman=None,
):
    """
    Finalize a reservation. If the provider cost is unknown,
    charge the conservative estimate instead of assuming zero.
    """
    ensure_budget_tables(db)

    row = db.execute(text("""
        SELECT estimated_cost_toman, status
        FROM platform_feature_usage
        WHERE id=:id
    """), {"id": reservation_id}).mappings().first()

    if not row or row["status"] != "reserved":
        return False

    estimated = int(row["estimated_cost_toman"] or 0)

    if actual_cost_toman is None:
        final_cost = estimated
    else:
        final_cost = max(0, int(actual_cost_toman))

    updated = db.execute(text("""
        UPDATE platform_feature_usage
        SET status=:status,
            actual_cost_toman=:cost,
            finished_at=:finished
        WHERE id=:id AND status='reserved'
    """), {
        "status": "succeeded" if success else "failed",
        "cost": final_cost,
        "finished": utc_now(),
        "id": reservation_id,
    })

    return updated.rowcount == 1


def feature_usage_summary(db, feature_code):
    ensure_budget_tables(db)

    month = datetime.now(timezone.utc).strftime("%Y-%m")

    row = db.execute(text("""
        SELECT
            COUNT(*) AS requests,
            COALESCE(SUM(actual_cost_toman), 0) AS actual_cost,
            COALESCE(SUM(
                CASE WHEN status='reserved'
                     THEN estimated_cost_toman ELSE 0 END
            ), 0) AS reserved_cost
        FROM platform_feature_usage
        WHERE feature_code=:feature
          AND substr(created_at, 1, 7)=:month
    """), {
        "feature": feature_code,
        "month": month,
    }).mappings().first()

    return {
        "requests": int(row["requests"] or 0),
        "actual_cost_toman": int(row["actual_cost"] or 0),
        "reserved_cost_toman": int(row["reserved_cost"] or 0),
    }
