from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from app.routers.auth import current_user

router = APIRouter(prefix="/api/admin/stage7", tags=["Stage 7 Administration"])


def admin_user(user: User = Depends(current_user)):
    if user.role != "admin" or user.status != "active":
        raise HTTPException(403, "Active administrator access required")
    return user


class TopupReview(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    description: str = Field(default="", max_length=1000)


class SettlementReview(BaseModel):
    decision: str = Field(pattern="^(paid|reject)$")
    reference: str = Field(default="", max_length=120)


def audit(db, admin, action, resource, resource_id=None, details=""):
    db.execute(text("""
        INSERT INTO admin_audit_logs
        (admin_user_id, action, resource, resource_id, details)
        VALUES (:admin, :action, :resource, :resource_id, :details)
    """), {
        "admin": admin.id,
        "action": action,
        "resource": resource,
        "resource_id": str(resource_id) if resource_id is not None else None,
        "details": details[:2000]
    })


@router.get("/overview")
def financial_overview(
    admin: User = Depends(admin_user),
    db: Session = Depends(get_db)
):
    wallets = db.execute(text("""
        SELECT COUNT(*) AS count,
               COALESCE(SUM(balance_toman), 0) AS balance
        FROM wallets
    """)).mappings().one()

    topups = db.execute(text("""
        SELECT COUNT(*) AS count,
               COALESCE(SUM(amount_toman), 0) AS amount
        FROM wallet_topups WHERE status = 'pending'
    """)).mappings().one()

    orders = db.execute(text("""
        SELECT COUNT(*) AS count,
               COALESCE(SUM(total_toman), 0) AS amount
        FROM marketplace_orders WHERE payment_status = 'pending'
    """)).mappings().one()

    settlements = db.execute(text("""
        SELECT COUNT(*) AS count,
               COALESCE(SUM(amount_toman), 0) AS amount
        FROM seller_settlements WHERE status = 'pending'
    """)).mappings().one()

    return {
        "wallets": dict(wallets),
        "pending_topups": dict(topups),
        "pending_orders": dict(orders),
        "pending_settlements": dict(settlements)
    }


@router.get("/wallets")
def list_wallets(
    admin: User = Depends(admin_user),
    db: Session = Depends(get_db),
    q: str = "",
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=100)
):
    where = ""
    params = {"offset": (page - 1) * limit, "limit": limit}

    if q.strip():
        where = """
        WHERE CAST(u.id AS TEXT) LIKE :q
           OR u.email LIKE :q
           OR u.full_name LIKE :q
        """
        params["q"] = f"%{q.strip()}%"

    rows = db.execute(text(f"""
        SELECT w.id, w.user_id, w.balance_toman, w.updated_at,
               u.email, u.full_name
        FROM wallets w
        JOIN users u ON u.id = w.user_id
        {where}
        ORDER BY w.updated_at DESC
        LIMIT :limit OFFSET :offset
    """), params).mappings().all()

    return {"items": [dict(row) for row in rows], "page": page}


@router.get("/transactions")
def list_transactions(
    admin: User = Depends(admin_user),
    db: Session = Depends(get_db),
    user_id: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500)
):
    condition = "WHERE user_id = :user_id" if user_id else ""
    rows = db.execute(text(f"""
        SELECT id, wallet_id, user_id, amount_toman,
               transaction_type, status, reference,
               description, created_at
        FROM wallet_transactions
        {condition}
        ORDER BY id DESC LIMIT :limit
    """), {"user_id": user_id, "limit": limit}).mappings().all()

    return {"items": [dict(row) for row in rows]}


@router.get("/topups")
def list_topups(
    admin: User = Depends(admin_user),
    db: Session = Depends(get_db),
    status: str = Query("pending", pattern="^(pending|approved|rejected|all)$"),
    limit: int = Query(100, ge=1, le=500)
):
    condition = "WHERE t.status = :status" if status != "all" else ""
    rows = db.execute(text(f"""
        SELECT t.*, u.email, u.full_name
        FROM wallet_topups t
        JOIN users u ON u.id = t.user_id
        {condition}
        ORDER BY t.id DESC LIMIT :limit
    """), {"status": status, "limit": limit}).mappings().all()

    return {"items": [dict(row) for row in rows]}


@router.post("/topups/{topup_id}/review")
def review_topup(
    topup_id: int,
    data: TopupReview,
    admin: User = Depends(admin_user),
    db: Session = Depends(get_db)
):
    try:
        result = db.execute(text("""
            UPDATE wallet_topups
            SET status = :status,
                reviewed_by = :admin,
                reviewed_at = CURRENT_TIMESTAMP
            WHERE id = :id AND status = 'pending'
        """), {
            "status": "approved" if data.decision == "approve" else "rejected",
            "admin": admin.id,
            "id": topup_id
        })

        if result.rowcount != 1:
            db.rollback()
            raise HTTPException(409, "Top-up not found or already reviewed")

        topup = db.execute(text("""
            SELECT id, user_id, amount_toman
            FROM wallet_topups WHERE id = :id
        """), {"id": topup_id}).mappings().one()

        if data.decision == "approve":
            db.execute(text("""
                INSERT INTO wallets (user_id, balance_toman)
                VALUES (:user_id, 0)
                ON CONFLICT(user_id) DO NOTHING
            """), {"user_id": topup["user_id"]})

            wallet = db.execute(text("""
                SELECT id FROM wallets WHERE user_id = :user_id
            """), {"user_id": topup["user_id"]}).mappings().one()

            db.execute(text("""
                UPDATE wallets
                SET balance_toman = balance_toman + :amount,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = :wallet_id
            """), {
                "amount": topup["amount_toman"],
                "wallet_id": wallet["id"]
            })

            db.execute(text("""
                INSERT INTO wallet_transactions
                (wallet_id, user_id, amount_toman, transaction_type,
                 status, reference, description)
                VALUES (:wallet, :user, :amount, 'topup',
                        'completed', :reference, :description)
            """), {
                "wallet": wallet["id"],
                "user": topup["user_id"],
                "amount": topup["amount_toman"],
                "reference": f"TOPUP-{topup_id}",
                "description": data.description or "Admin-approved manual top-up"
            })

        if data.decision == "approve":
            buyer = db.get(User, int(topup["user_id"]))
            if buyer:
                from app.services.automation_service import emit_event
                emit_event(db, "topup_approved", buyer, f"TOPUP-APPROVED-{topup_id}",
                           {"amount": int(topup["amount_toman"]), "topup_id": topup_id})

        audit(
            db, admin, f"topup_{data.decision}",
            "wallet_topup", topup_id, data.description
        )
        db.commit()

        return {"ok": True, "topup_id": topup_id, "status": data.decision}

    except HTTPException:
        raise
    except Exception:
        db.rollback()
        raise HTTPException(500, "Top-up review failed")


@router.get("/orders")
def list_orders(
    admin: User = Depends(admin_user),
    db: Session = Depends(get_db),
    status: str = "",
    limit: int = Query(100, ge=1, le=500)
):
    condition = "WHERE status = :status" if status else ""
    rows = db.execute(text(f"""
        SELECT o.*, u.email, u.full_name
        FROM marketplace_orders o
        JOIN users u ON u.id = o.user_id
        {condition}
        ORDER BY o.id DESC LIMIT :limit
    """), {"status": status, "limit": limit}).mappings().all()

    return {"items": [dict(row) for row in rows]}


@router.get("/settlements")
def list_settlements(
    admin: User = Depends(admin_user),
    db: Session = Depends(get_db),
    status: str = Query("pending", pattern="^(pending|paid|rejected|all)$"),
    limit: int = Query(100, ge=1, le=500)
):
    condition = "WHERE s.status = :status" if status != "all" else ""
    rows = db.execute(text(f"""
        SELECT s.*, ms.display_name AS seller_name
        FROM seller_settlements s
        LEFT JOIN marketplace_sellers ms ON ms.id = s.seller_id
        {condition}
        ORDER BY s.id DESC LIMIT :limit
    """), {"status": status, "limit": limit}).mappings().all()

    return {"items": [dict(row) for row in rows]}


@router.post("/settlements/{settlement_id}/review")
def review_settlement(
    settlement_id: int,
    data: SettlementReview,
    admin: User = Depends(admin_user),
    db: Session = Depends(get_db)
):
    try:
        settlement_status = "rejected" if data.decision == "reject" else data.decision
        result = db.execute(text("""
            UPDATE seller_settlements
            SET status = :status,
                reference = :reference,
                reviewed_by = :admin,
                reviewed_at = CURRENT_TIMESTAMP
            WHERE id = :id AND status = 'pending'
        """), {
            "status": settlement_status,
            "reference": data.reference.strip(),
            "admin": admin.id,
            "id": settlement_id
        })

        if result.rowcount != 1:
            db.rollback()
            raise HTTPException(409, "Settlement not found or already reviewed")

        audit(
            db, admin, f"settlement_{settlement_status}",
            "seller_settlement", settlement_id, data.reference
        )
        db.commit()

        return {
            "ok": True,
            "settlement_id": settlement_id,
            "status": settlement_status
        }

    except HTTPException:
        raise
    except Exception:
        db.rollback()
        raise HTTPException(500, "Settlement review failed")


@router.get("/audit")
def audit_logs(
    admin: User = Depends(admin_user),
    db: Session = Depends(get_db),
    limit: int = Query(100, ge=1, le=500)
):
    rows = db.execute(text("""
        SELECT a.*, u.email AS admin_email
        FROM admin_audit_logs a
        LEFT JOIN users u ON u.id = a.admin_user_id
        ORDER BY a.id DESC LIMIT :limit
    """), {"limit": limit}).mappings().all()

    return {"items": [dict(row) for row in rows]}
