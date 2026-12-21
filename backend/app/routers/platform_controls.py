from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import get_db
from app.routers.auth import current_user
from app.services.media_budget import (
    FEATURES,
    ensure_budget_tables,
    feature_usage_summary,
)

router = APIRouter(tags=["Platform Controls"])


class FeatureUpdate(BaseModel):
    enabled: bool = False
    daily_limit: int = Field(default=10, ge=0, le=10000)
    monthly_budget_toman: int = Field(default=0, ge=0, le=100000000000)
    estimated_cost_toman: int = Field(default=0, ge=0, le=1000000000)


def require_admin(user=Depends(current_user)):
    if getattr(user, "role", None) != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


def get_feature_rows(db):
    ensure_budget_tables(db)

    rows = db.execute(text("""
        SELECT code, enabled, daily_limit, monthly_budget_toman,
               estimated_cost_toman, updated_at
        FROM platform_feature_settings
        ORDER BY code
    """)).mappings().all()

    return {
        row["code"]: {
            "enabled": bool(row["enabled"]),
            "daily_limit": int(row["daily_limit"]),
            "monthly_budget_toman": int(row["monthly_budget_toman"]),
            "estimated_cost_toman": int(row["estimated_cost_toman"]),
            "updated_at": row["updated_at"],
        }
        for row in rows
    }


@router.get("/api/admin/platform/features")
def admin_get_features(
    db: Session = Depends(get_db),
    admin=Depends(require_admin),
):
    return {
        "features": get_feature_rows(db),
        "feature_names": FEATURES,
    }


@router.put("/api/admin/platform/features/{feature_code}")
def admin_update_feature(
    feature_code: str,
    payload: FeatureUpdate,
    db: Session = Depends(get_db),
    admin=Depends(require_admin),
):
    if feature_code not in FEATURES:
        raise HTTPException(status_code=404, detail="Unknown feature")

    ensure_budget_tables(db)

    if feature_code in {"document_analyze", "image_edit", "image_vision", "ai_agents"} and payload.enabled and (
        payload.monthly_budget_toman <= 0 or payload.estimated_cost_toman <= 0
    ):
        raise HTTPException(
            status_code=422,
            detail="برای فعال‌سازی قابلیت دارای مصرف API، سقف هزینه ماهانه و هزینه تخمینی هر درخواست الزامی است."
        )

    if payload.monthly_budget_toman > 0 and payload.estimated_cost_toman <= 0:
        raise HTTPException(
            status_code=422,
            detail="برای تعیین سقف بودجه، هزینه تخمینی هر درخواست الزامی است."
        )

    db.execute(text("""
        UPDATE platform_feature_settings
        SET enabled=:enabled,
            daily_limit=:daily_limit,
            monthly_budget_toman=:budget,
            estimated_cost_toman=:estimate,
            updated_at=:updated
        WHERE code=:code
    """), {
        "enabled": int(payload.enabled),
        "daily_limit": payload.daily_limit,
        "budget": payload.monthly_budget_toman,
        "estimate": payload.estimated_cost_toman,
        "updated": datetime.now(timezone.utc).isoformat(),
        "code": feature_code,
    })

    db.commit()

    return {
        "success": True,
        "feature": feature_code,
        "settings": get_feature_rows(db)[feature_code],
    }


@router.get("/api/admin/platform/features/usage")
def admin_feature_usage(
    db: Session = Depends(get_db),
    admin=Depends(require_admin),
):
    ensure_budget_tables(db)

    return {
        code: feature_usage_summary(db, code)
        for code in FEATURES
    }


@router.get("/api/platform/features")
def public_get_features(db: Session = Depends(get_db)):
    rows = get_feature_rows(db)

    return {
        "features": {
            code: {
                "enabled": settings["enabled"],
                "daily_limit": settings["daily_limit"],
            }
            for code, settings in rows.items()
        }
    }
