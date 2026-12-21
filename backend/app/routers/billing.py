from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse
from html import escape as html_escape
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User, Subscription
from app.routers.auth import current_user


router = APIRouter(
    prefix="/api/billing",
    tags=["Billing and Wallet"]
)


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def admin_user(user=Depends(current_user)):
    if user.role != "admin" or user.status != "active":
        raise HTTPException(403, "Administrator access required")

    return user


class TopupCreate(BaseModel):
    amount_toman: int = Field(gt=0, le=500000000)
    receipt_url: str = Field(min_length=1, max_length=1000)


class SubscribeInput(BaseModel):
    plan_id: int = Field(gt=0)


class TopupReviewInput(BaseModel):
    decision: str = Field(pattern="^(approved|rejected)$")
    description: str = Field(default="", max_length=1000)


def ensure_tables(db):
    statements = [
        """
        CREATE TABLE IF NOT EXISTS wallets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL UNIQUE,
            balance_toman INTEGER NOT NULL DEFAULT 0,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(user_id) REFERENCES users(id)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS wallet_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            wallet_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            amount_toman INTEGER NOT NULL,
            transaction_type VARCHAR(40) NOT NULL,
            status VARCHAR(30) NOT NULL DEFAULT 'completed',
            reference VARCHAR(180) UNIQUE,
            description TEXT DEFAULT '',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(wallet_id) REFERENCES wallets(id),
            FOREIGN KEY(user_id) REFERENCES users(id)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS wallet_topups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            amount_toman INTEGER NOT NULL,
            receipt_url TEXT NOT NULL,
            status VARCHAR(30) NOT NULL DEFAULT 'pending',
            reviewed_by INTEGER,
            reviewed_at DATETIME,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(user_id) REFERENCES users(id)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS admin_audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            admin_user_id INTEGER,
            action VARCHAR(100) NOT NULL,
            resource VARCHAR(100) NOT NULL,
            resource_id VARCHAR(100),
            details TEXT DEFAULT '',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """,
    ]

    for statement in statements:
        db.execute(text(statement))

    db.execute(text("""
        CREATE INDEX IF NOT EXISTS ix_wallet_transactions_user
        ON wallet_transactions(user_id, id)
    """))


    db.commit()


def ensure_wallet(db, user_id):
    db.execute(text("""
        INSERT INTO wallets(user_id, balance_toman)
        VALUES(:uid, 0)
        ON CONFLICT(user_id) DO NOTHING
    """), {"uid": user_id})

    return db.execute(text("""
        SELECT id, balance_toman
        FROM wallets
        WHERE user_id=:uid
    """), {"uid": user_id}).mappings().one()


def audit(db, admin_id, action, resource, resource_id, details=""):
    db.execute(text("""
        INSERT INTO admin_audit_logs
        (admin_user_id, action, resource, resource_id, details)
        VALUES(:admin, :action, :resource, :resource_id, :details)
    """), {
        "admin": admin_id,
        "action": action,
        "resource": resource,
        "resource_id": str(resource_id),
        "details": details[:2000]
    })


@router.get("/plans")
def public_plans(db: Session = Depends(get_db)):
    rows = db.execute(text("""
        SELECT id,code,name,description,price_toman,daily_message_limit,duration_days
        FROM plans WHERE is_active=1 ORDER BY price_toman,id
    """)).mappings().all()
    return {"items": [dict(row) for row in rows]}


@router.get("/payment-instructions")
def payment_instructions(db: Session = Depends(get_db)):
    from sqlalchemy import inspect
    if "platform_settings" not in inspect(db.get_bind()).get_table_names():
        return {"instructions": "برای شارژ کیف پول، ابتدا با پشتیبانی تماس بگیرید."}
    value = db.execute(text("""
        SELECT setting_value FROM platform_settings WHERE setting_key='payment_instructions'
    """)).scalar()
    return {"instructions": value or "اطلاعات پرداخت هنوز توسط مدیر تنظیم نشده است."}


@router.get("/me")
def billing_me(
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    ensure_tables(db)

    wallet = ensure_wallet(db, user.id)

    subscription = db.execute(text("""
        SELECT s.id, s.plan_id, s.status, s.started_at,
               s.expires_at, s.amount_paid,
               p.name AS plan_name,
               p.daily_message_limit, p.duration_days
        FROM subscriptions s
        JOIN plans p ON p.id=s.plan_id
        WHERE s.user_id=:uid
          AND s.status='active'
          AND (s.expires_at IS NULL OR s.expires_at > CURRENT_TIMESTAMP)
        ORDER BY s.id DESC LIMIT 1
    """), {"uid": user.id}).mappings().first()

    return {
        "wallet": {
            "balance_toman": wallet["balance_toman"]
        },
        "subscription": dict(subscription) if subscription else None
    }


@router.get("/invoices")
def list_invoices(user: User = Depends(current_user), db: Session = Depends(get_db)):
    ensure_tables(db)
    rows = db.execute(text("""
        SELECT id,amount_toman,transaction_type,status,reference,description,created_at
        FROM wallet_transactions WHERE user_id=:uid
        ORDER BY id DESC LIMIT 100
    """), {"uid": user.id}).mappings().all()
    return {"items": [dict(row) for row in rows]}


@router.get("/invoices/{transaction_id}", response_class=HTMLResponse)
def view_invoice(transaction_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ensure_tables(db)
    row = db.execute(text("""
        SELECT id,amount_toman,transaction_type,status,reference,description,created_at
        FROM wallet_transactions WHERE id=:id AND user_id=:uid
    """), {"id": transaction_id, "uid": user.id}).mappings().first()
    if not row:
        raise HTTPException(404, "Invoice not found")
    labels = {
        "topup": "شارژ کیف پول",
        "subscription": "خرید اشتراک",
        "marketplace_purchase": "خرید محصول",
        "marketplace_refund": "بازگشت وجه",
        "referral_reward": "پاداش دعوت",
    }
    amount = abs(int(row["amount_toman"]))
    title = labels.get(row["transaction_type"], "تراکنش حساب")
    html = f"""<!doctype html><html lang="fa" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>فاکتور AIN-{transaction_id:08d}</title><style>body{{margin:0;padding:32px;background:#f2f5fa;color:#172033;font-family:Tahoma,Arial,sans-serif}}main{{max-width:720px;margin:auto;padding:32px;background:#fff;border:1px solid #dce4ef;border-radius:18px}}header{{display:flex;justify-content:space-between;gap:16px;border-bottom:1px solid #e4e9f1;padding-bottom:18px}}h1{{font-size:22px}}.muted{{color:#64748b;font-size:13px}}table{{width:100%;margin-top:24px;border-collapse:collapse}}td{{padding:13px;border-bottom:1px solid #e8edf4}}td:last-child{{text-align:left}}.total{{font-size:20px;font-weight:bold;color:#078a9b}}button{{margin-top:24px;padding:12px 20px;border:0;border-radius:10px;background:#087f8c;color:white;font:inherit;cursor:pointer}}@media print{{body{{padding:0;background:#fff}}main{{border:0;max-width:none}}button{{display:none}}}}</style></head><body><main><header><div><h1>فاکتور AI Nova</h1><p class="muted">هوش مصنوعی، فراتر از تصور</p></div><div><strong>AIN-{transaction_id:08d}</strong><p class="muted">{html_escape(str(row['created_at'] or ''))}</p></div></header><table><tr><td>نام کاربر</td><td>{html_escape(user.full_name)}</td></tr><tr><td>ایمیل</td><td>{html_escape(user.email or '—')}</td></tr><tr><td>شرح</td><td>{html_escape(row['description'] or title)}</td></tr><tr><td>نوع تراکنش</td><td>{html_escape(title)}</td></tr><tr><td>شناسه پیگیری</td><td>{html_escape(row['reference'] or '—')}</td></tr><tr><td>وضعیت</td><td>{html_escape(str(row['status']))}</td></tr><tr><td>مبلغ</td><td class="total">{amount:,} تومان</td></tr></table><p class="muted">این سند گزارش تراکنش ثبت‌شده در حساب AI Nova است و جایگزین صورتحساب مالیاتی رسمی نیست.</p><button onclick="window.print()">چاپ / ذخیره PDF</button></main></body></html>"""
    return HTMLResponse(html)


@router.post("/topups")
def create_topup(
    data: TopupCreate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    ensure_tables(db)

    if user.status != "active":
        raise HTTPException(403, "Account is not active")

    result = db.execute(text("""
        INSERT INTO wallet_topups
        (user_id, amount_toman, receipt_url, status)
        VALUES(:uid, :amount, :receipt, 'pending')
    """), {
        "uid": user.id,
        "amount": data.amount_toman,
        "receipt": data.receipt_url.strip()
    })

    db.commit()

    return {
        "success": True,
        "topup_id": result.lastrowid,
        "status": "pending"
    }


@router.get("/topups")
def my_topups(
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    limit: int = Query(50, ge=1, le=100)
):
    ensure_tables(db)

    rows = db.execute(text("""
        SELECT id, amount_toman, receipt_url, status,
               reviewed_at, created_at
        FROM wallet_topups
        WHERE user_id=:uid
        ORDER BY id DESC LIMIT :limit
    """), {
        "uid": user.id,
        "limit": limit
    }).mappings().all()

    return {"items": [dict(row) for row in rows]}


@router.post("/subscribe")
def subscribe(
    data: SubscribeInput,
    user: User = Depends(current_user),
    db: Session = Depends(get_db)
):
    ensure_tables(db)

    if user.status != "active":
        raise HTTPException(403, "Account is not active")

    try:
        plan = db.execute(text("""
            SELECT id, name, price_toman, daily_message_limit, duration_days
            FROM plans
            WHERE id=:id AND is_active=1
        """), {"id": data.plan_id}).mappings().first()

        if not plan:
            raise HTTPException(404, "Active plan not found")

        if int(plan["price_toman"]) <= 0:
            raise HTTPException(
                400,
                "Free plan does not require wallet payment"
            )

        wallet = ensure_wallet(db, user.id)

        active = db.execute(text("""
            SELECT id, expires_at
            FROM subscriptions
            WHERE user_id=:uid
              AND status='active'
              AND (expires_at IS NULL OR expires_at > CURRENT_TIMESTAMP)
            ORDER BY id DESC LIMIT 1
        """), {"uid": user.id}).mappings().first()

        if active:
            raise HTTPException(
                409,
                "An active subscription already exists"
            )

        amount = int(plan["price_toman"])

        changed = db.execute(text("""
            UPDATE wallets
            SET balance_toman=balance_toman-:amount,
                updated_at=CURRENT_TIMESTAMP
            WHERE id=:wallet
              AND balance_toman >= :amount
        """), {
            "amount": amount,
            "wallet": wallet["id"]
        })

        if changed.rowcount != 1:
            raise HTTPException(402, "Insufficient wallet balance")

        now = utcnow()
        duration_days = max(1, int(plan["duration_days"] or 30))
        expires = now + timedelta(days=duration_days)

        subscription_reference = f"SUB-{user.id}-{now.strftime('%Y%m%d%H%M%S%f')}"
        db.execute(text("""
            INSERT INTO wallet_transactions(
                wallet_id, user_id, amount_toman,
                transaction_type, status, reference, description
            )
            VALUES(
                :wallet, :uid, :amount,
                'subscription', 'completed', :reference, :description
            )
        """), {
            "wallet": wallet["id"],
            "uid": user.id,
            "amount": -amount,
            "reference": subscription_reference,
            "description": f"Subscription: {plan['name']}"
        })

        db.execute(text("""
            INSERT INTO subscriptions(
                user_id, plan_id, status, started_at,
                expires_at, amount_paid, created_at
            )
            VALUES(
                :uid, :plan, 'active', :started,
                :expires, :amount, :started
            )
        """), {
            "uid": user.id,
            "plan": plan["id"],
            "started": now,
            "expires": expires,
            "amount": amount
        })

        from app.services.referral_service import award_purchase_rewards
        award_purchase_rewards(db, user, amount, subscription_reference,
                               description=f"Subscription: {plan['name']}")
        from app.services.automation_service import emit_event
        emit_event(db, "subscription_purchased", user, subscription_reference,
                   {"amount": amount, "plan": plan["name"]})
        db.commit()

        return {
            "success": True,
            "plan": plan["name"],
            "amount_paid": amount,
            "expires_at": expires.isoformat()
        }

    except HTTPException:
        db.rollback()
        raise

    except Exception:
        db.rollback()
        raise HTTPException(500, "Subscription purchase failed")


@router.get("/admin/topups")
def admin_topups(
    admin: User = Depends(admin_user),
    db: Session = Depends(get_db),
    status: str = Query("pending", pattern="^(pending|approved|rejected|all)$"),
    limit: int = Query(100, ge=1, le=500)
):
    ensure_tables(db)

    condition = "WHERE t.status=:status" if status != "all" else ""

    rows = db.execute(text(f"""
        SELECT t.*, u.email, u.full_name
        FROM wallet_topups t
        JOIN users u ON u.id=t.user_id
        {condition}
        ORDER BY t.id DESC LIMIT :limit
    """), {
        "status": status,
        "limit": limit
    }).mappings().all()

    return {"items": [dict(row) for row in rows]}


@router.post("/admin/topups/{topup_id}/review")
def review_topup(
    topup_id: int,
    data: TopupReviewInput,
    admin: User = Depends(admin_user),
    db: Session = Depends(get_db)
):
    ensure_tables(db)

    try:
        topup = db.execute(text("""
            SELECT id, user_id, amount_toman, status
            FROM wallet_topups
            WHERE id=:id
        """), {"id": topup_id}).mappings().first()

        if not topup:
            raise HTTPException(404, "Top-up not found")

        if topup["status"] != "pending":
            raise HTTPException(409, "Top-up already reviewed")

        amount = int(topup["amount_toman"])

        if amount <= 0:
            raise HTTPException(400, "Invalid top-up amount")

        decision = data.decision

        changed = db.execute(text("""
            UPDATE wallet_topups
            SET status=:status,
                reviewed_by=:admin,
                reviewed_at=CURRENT_TIMESTAMP
            WHERE id=:id AND status='pending'
        """), {
            "status": decision,
            "admin": admin.id,
            "id": topup_id
        })

        if changed.rowcount != 1:
            raise HTTPException(409, "Top-up already processed")

        if decision == "approved":
            wallet = ensure_wallet(db, topup["user_id"])

            db.execute(text("""
                UPDATE wallets
                SET balance_toman=balance_toman+:amount,
                    updated_at=CURRENT_TIMESTAMP
                WHERE id=:wallet
            """), {
                "amount": amount,
                "wallet": wallet["id"]
            })

            db.execute(text("""
                INSERT INTO wallet_transactions(
                    wallet_id, user_id, amount_toman,
                    transaction_type, status,
                    reference, description
                )
                VALUES(
                    :wallet, :uid, :amount,
                    'topup', 'completed',
                    :reference, :description
                )
            """), {
                "wallet": wallet["id"],
                "uid": topup["user_id"],
                "amount": amount,
                "reference": f"TOPUP-{topup_id}",
                "description": data.description or "Admin-approved top-up"
            })

        if decision == "approved":
            buyer = db.get(User, int(topup["user_id"]))
            if buyer:
                from app.services.automation_service import emit_event
                emit_event(db, "topup_approved", buyer, f"TOPUP-APPROVED-{topup_id}",
                           {"amount": amount, "topup_id": topup_id})

        audit(
            db,
            admin.id,
            f"topup_{decision}",
            "wallet_topup",
            topup_id,
            data.description
        )

        db.commit()

        return {
            "success": True,
            "topup_id": topup_id,
            "status": decision
        }

    except HTTPException:
        db.rollback()
        raise

    except Exception:
        db.rollback()
        raise HTTPException(500, "Top-up review failed")


@router.get("/admin/plans")
def admin_plans(
    admin: User = Depends(admin_user),
    db: Session = Depends(get_db)
):
    rows = db.execute(text("""
        SELECT id, code, name, description,
               price_toman, daily_message_limit, duration_days, is_active
        FROM plans
        ORDER BY price_toman
    """)).mappings().all()

    return {"items": [dict(row) for row in rows]}


@router.get("/admin/subscriptions")
def admin_subscriptions(
    admin: User = Depends(admin_user),
    db: Session = Depends(get_db),
    limit: int = Query(100, ge=1, le=500)
):
    ensure_tables(db)

    rows = db.execute(text("""
        SELECT s.*, u.email, u.full_name, p.name AS plan_name
        FROM subscriptions s
        JOIN users u ON u.id=s.user_id
        JOIN plans p ON p.id=s.plan_id
        ORDER BY s.id DESC LIMIT :limit
    """), {"limit": limit}).mappings().all()

    return {"items": [dict(row) for row in rows]}
