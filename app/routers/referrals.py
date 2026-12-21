from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from app.routers.auth import current_user
from app.services.referral_service import (
    ensure_referral_tables,
    ensure_user_referral_code,
    get_setting,
)

router = APIRouter(tags=["Referrals and Loyalty"])


def admin_required(user: User = Depends(current_user)):
    if user.status != "active" or user.role not in {"admin", "superadmin"}:
        raise HTTPException(403, "Admin access required")
    return user


class ReferralApplyInput(BaseModel):
    referral_code: str = Field(min_length=4, max_length=16)


class ReferralSettingsInput(BaseModel):
    referral_reward_toman: int = Field(default=0, ge=0, le=100000000)
    loyalty_rate_percent: int = Field(default=0, ge=0, le=20)


@router.get("/api/referrals/me")
def my_referral(user: User = Depends(current_user), db: Session = Depends(get_db)):
    ensure_referral_tables(db)
    code = ensure_user_referral_code(db, user)
    count = db.execute(text("SELECT COUNT(*) FROM referral_rewards WHERE referrer_user_id=:uid"),
                       {"uid": user.id}).scalar() or 0
    total_reward = db.execute(text("SELECT COALESCE(SUM(reward_toman),0) FROM referral_rewards WHERE referrer_user_id=:uid"),
                              {"uid": user.id}).scalar() or 0
    points = db.execute(text("SELECT COALESCE(SUM(points),0) FROM loyalty_transactions WHERE user_id=:uid"),
                        {"uid": user.id}).scalar() or 0
    db.commit()
    return {
        "referral_code": code,
        "referred_by": user.referred_by_id,
        "referrals_count": int(count),
        "referral_rewards_toman": int(total_reward),
        "loyalty_points": int(points),
    }


@router.post("/api/referrals/apply")
def apply_referral(data: ReferralApplyInput, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.status != "active":
        raise HTTPException(403, "User is not active")
    ensure_referral_tables(db)
    ensure_user_referral_code(db, user)
    if user.referred_by_id:
        raise HTTPException(409, "Referral code has already been applied")
    code = data.referral_code.strip().upper()
    referrer = db.query(User).filter(User.referral_code == code).first()
    if not referrer:
        raise HTTPException(404, "Referral code not found")
    if referrer.id == user.id:
        raise HTTPException(400, "You cannot use your own referral code")
    purchases = db.execute(text("""
        SELECT COUNT(*) FROM wallet_transactions
        WHERE user_id=:uid AND transaction_type IN ('subscription','marketplace_purchase')
    """), {"uid": user.id}).scalar() or 0
    if purchases:
        raise HTTPException(409, "Referral code can only be applied before the first purchase")
    user.referred_by_id = referrer.id
    db.commit()
    return {"ok": True, "message": "Referral code applied successfully"}


@router.get("/api/loyalty/me")
def my_loyalty(user: User = Depends(current_user), db: Session = Depends(get_db)):
    ensure_referral_tables(db)
    points = db.execute(text("SELECT COALESCE(SUM(points),0) FROM loyalty_transactions WHERE user_id=:uid"),
                        {"uid": user.id}).scalar() or 0
    rows = db.execute(text("""
        SELECT points,transaction_type,description,created_at
        FROM loyalty_transactions WHERE user_id=:uid ORDER BY id DESC LIMIT 20
    """), {"uid": user.id}).mappings().all()
    return {"points": int(points), "items": [dict(row) for row in rows]}


@router.get("/api/admin/referrals/settings")
def get_referral_settings(admin: User = Depends(admin_required), db: Session = Depends(get_db)):
    ensure_referral_tables(db)
    return {
        "referral_reward_toman": get_setting(db, "referral_reward_toman", 0),
        "loyalty_rate_percent": get_setting(db, "loyalty_rate_percent", 0),
    }


@router.put("/api/admin/referrals/settings")
def update_referral_settings(data: ReferralSettingsInput, admin: User = Depends(admin_required), db: Session = Depends(get_db)):
    ensure_referral_tables(db)
    for key, value in {
        "referral_reward_toman": data.referral_reward_toman,
        "loyalty_rate_percent": data.loyalty_rate_percent,
    }.items():
        db.execute(text("""
            INSERT INTO platform_settings(setting_key,setting_value,updated_by,updated_at)
            VALUES(:key,:value,:admin,CURRENT_TIMESTAMP)
            ON CONFLICT(setting_key) DO UPDATE SET
                setting_value=excluded.setting_value,
                updated_by=excluded.updated_by,
                updated_at=CURRENT_TIMESTAMP
        """), {"key": key, "value": str(value), "admin": admin.id})
    db.commit()
    return {"ok": True, **get_referral_settings(admin, db)}


@router.get("/api/admin/referrals")
def admin_referrals(admin: User = Depends(admin_required), db: Session = Depends(get_db)):
    ensure_referral_tables(db)
    rows = db.execute(text("""
        SELECT r.id,r.reward_toman,r.status,r.reference,r.created_at,
               referrer.full_name AS referrer_name,referrer.email AS referrer_email,
               referred.full_name AS referred_name,referred.email AS referred_email
        FROM referral_rewards r
        JOIN users referrer ON referrer.id=r.referrer_user_id
        JOIN users referred ON referred.id=r.referred_user_id
        ORDER BY r.id DESC LIMIT 200
    """)).mappings().all()
    return {"items": [dict(row) for row in rows]}
