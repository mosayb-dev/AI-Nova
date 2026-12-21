from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from app.routers.auth import current_user


router = APIRouter(tags=["Marketplace"])


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def ensure_tables(db: Session):
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS marketplace_sellers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL UNIQUE,
            display_name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            commission_percent REAL NOT NULL DEFAULT 10,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """))

    db.execute(text("""
        CREATE TABLE IF NOT EXISTS marketplace_products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            seller_id INTEGER NULL,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            category TEXT NOT NULL DEFAULT 'general',
            price_toman INTEGER NOT NULL DEFAULT 0,
            inventory INTEGER NOT NULL DEFAULT 0,
            image_url TEXT NULL,
            is_active INTEGER NOT NULL DEFAULT 1,
            is_featured INTEGER NOT NULL DEFAULT 0,
            product_type TEXT NOT NULL DEFAULT 'digital',
            delivery_mode TEXT NOT NULL DEFAULT 'manual',
            delivery_instructions TEXT NOT NULL DEFAULT '',
            duration_days INTEGER NOT NULL DEFAULT 30,
            sort_order INTEGER NOT NULL DEFAULT 0,
            track_inventory INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(seller_id) REFERENCES marketplace_sellers(id)
        )
    """))

    db.execute(text("""
        CREATE TABLE IF NOT EXISTS marketplace_categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            is_active INTEGER NOT NULL DEFAULT 1,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """))

    product_columns = {
        row[1] for row in db.execute(text("PRAGMA table_info(marketplace_products)")).all()
    }
    additions = {
        "product_type": "TEXT NOT NULL DEFAULT 'digital'",
        "delivery_mode": "TEXT NOT NULL DEFAULT 'manual'",
        "delivery_instructions": "TEXT NOT NULL DEFAULT ''",
        "duration_days": "INTEGER NOT NULL DEFAULT 30",
        "sort_order": "INTEGER NOT NULL DEFAULT 0",
        "track_inventory": "INTEGER NOT NULL DEFAULT 0",
    }
    for column, definition in additions.items():
        if column not in product_columns:
            db.execute(text(f"ALTER TABLE marketplace_products ADD COLUMN {column} {definition}"))

    category_defaults = [
        ("api", "API هوش مصنوعی", "کلید و دسترسی API سرویس‌های هوش مصنوعی", 1),
        ("chatbot", "چت‌بات و تولید محتوا", "اشتراک‌ها و ابزارهای گفت‌وگو و تولید محتوا", 2),
        ("design", "ساخت عکس و ویدئو", "ابزارهای طراحی، تصویر و ویدئو", 3),
        ("development", "برنامه‌نویسی", "ابزارها و دستیارهای توسعه نرم‌افزار", 4),
        ("packages", "پکیج هوش مصنوعی", "بسته‌ها و مجموعه ابزارهای هوش مصنوعی", 5),
        ("shared", "ابزارهای اشتراکی", "اشتراک‌ها و ابزارهای قابل استفاده مشترک", 6),
    ]
    timestamp = now_iso()
    for slug, name, description, order in category_defaults:
        db.execute(text("""
            INSERT INTO marketplace_categories(slug,name,description,is_active,sort_order,created_at,updated_at)
            VALUES(:slug,:name,:description,1,:order,:created,:updated)
            ON CONFLICT(slug) DO NOTHING
        """), {"slug": slug, "name": name, "description": description,
               "order": order, "created": timestamp, "updated": timestamp})

    initial_products = [
        ("اشتراک GPT", "اشتراک سرویس‌های GPT؛ قیمت و شرایط تحویل را مدیر تعیین می‌کند.", "chatbot"),
        ("اشتراک Gemini", "اشتراک سرویس Gemini؛ قیمت و شرایط تحویل را مدیر تعیین می‌کند.", "chatbot"),
        ("اشتراک Google AI Pro", "اشتراک Google AI Pro؛ قیمت و شرایط تحویل را مدیر تعیین می‌کند.", "chatbot"),
    ]
    for name, description, category in initial_products:
        exists = db.execute(text("SELECT id FROM marketplace_products WHERE name=:name AND seller_id IS NULL LIMIT 1"), {"name": name}).first()
        if not exists:
            db.execute(text("""
                INSERT INTO marketplace_products
                (seller_id,name,description,category,price_toman,inventory,image_url,is_active,is_featured,
                 product_type,delivery_mode,delivery_instructions,duration_days,sort_order,track_inventory,created_at,updated_at)
                VALUES(NULL,:name,:description,:category,0,0,NULL,0,0,'subscription','manual','',30,0,0,:created,:updated)
            """), {"name": name, "description": description, "category": category,
                   "created": timestamp, "updated": timestamp})

    db.execute(text("""
        CREATE INDEX IF NOT EXISTS ix_marketplace_products_active
        ON marketplace_products(is_active, is_featured, created_at)
    """))
    db.execute(text("""
        CREATE INDEX IF NOT EXISTS ix_marketplace_products_category
        ON marketplace_products(category)
    """))
    db.execute(text("""
        CREATE INDEX IF NOT EXISTS ix_marketplace_products_seller
        ON marketplace_products(seller_id)
    """))
    db.execute(text("""
        CREATE INDEX IF NOT EXISTS ix_marketplace_sellers_status
        ON marketplace_sellers(status)
    """))
    db.commit()


def admin_required(user: User = Depends(current_user)):
    if user.status != "active" or user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


def active_user(user: User = Depends(current_user)):
    if user.status != "active":
        raise HTTPException(status_code=403, detail="User account is not active")
    return user


def validate_image_url(value: Optional[str]):
    if value is None or value.strip() == "":
        return None
    value = value.strip()
    if not (value.startswith("https://") or value.startswith("http://")):
        raise HTTPException(status_code=422, detail="Image URL must use HTTP or HTTPS")
    if len(value) > 2000:
        raise HTTPException(status_code=422, detail="Image URL is too long")
    return value


def product_dict(row):
    return {
        "id": int(row["id"]),
        "seller_id": row["seller_id"],
        "seller_name": row["seller_name"] or "AI Nova",
        "name": row["name"],
        "description": row["description"],
        "category": row["category"],
        "category_name": row["category_name"] if "category_name" in row else row["category"],
        "price_toman": int(row["price_toman"]),
        "inventory": int(row["inventory"]),
        "image_url": row["image_url"],
        "is_active": bool(row["is_active"]),
        "is_featured": bool(row["is_featured"]),
        "product_type": row["product_type"] if "product_type" in row else "digital",
        "delivery_mode": row["delivery_mode"] if "delivery_mode" in row else "manual",
        "delivery_instructions": row["delivery_instructions"] if "delivery_instructions" in row else "",
        "duration_days": int(row["duration_days"] or 30) if "duration_days" in row else 30,
        "sort_order": int(row["sort_order"] or 0) if "sort_order" in row else 0,
        "track_inventory": bool(row["track_inventory"]) if "track_inventory" in row else False,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


PRODUCT_SELECT = """
    SELECT p.*, s.display_name AS seller_name, c.name AS category_name
    FROM marketplace_products p
    LEFT JOIN marketplace_sellers s ON s.id = p.seller_id
    LEFT JOIN marketplace_categories c ON c.slug = p.category
"""


class SellerApplication(BaseModel):
    display_name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=3000)


class SellerStatusInput(BaseModel):
    status: str = Field(pattern="^(pending|approved|rejected)$")
    commission_percent: float = Field(default=10, ge=0, le=90)


class ProductInput(BaseModel):
    name: str = Field(min_length=2, max_length=180)
    description: str = Field(default="", max_length=10000)
    category: str = Field(default="chatbot", min_length=2, max_length=80)
    price_toman: int = Field(ge=0, le=2000000000)
    inventory: int = Field(default=0, ge=0, le=100000000)
    image_url: Optional[str] = Field(default=None, max_length=2000)
    is_active: bool = True
    is_featured: bool = False
    product_type: str = Field(default="subscription", pattern="^(subscription|digital|service|physical)$")
    delivery_mode: str = Field(default="manual", pattern="^manual$")
    delivery_instructions: str = Field(default="", max_length=5000)
    duration_days: int = Field(default=30, ge=1, le=3650)
    sort_order: int = Field(default=0, ge=-100000, le=100000)
    track_inventory: bool = False


class SellerProductInput(BaseModel):
    name: str = Field(min_length=2, max_length=180)
    description: str = Field(default="", max_length=10000)
    category: str = Field(default="chatbot", min_length=2, max_length=80)
    price_toman: int = Field(ge=0, le=2000000000)
    inventory: int = Field(default=0, ge=0, le=100000000)
    image_url: Optional[str] = Field(default=None, max_length=2000)
    is_active: bool = True
    product_type: str = Field(default="digital", pattern="^(subscription|digital|service|physical)$")
    delivery_mode: str = Field(default="manual", pattern="^manual$")
    delivery_instructions: str = Field(default="", max_length=5000)
    duration_days: int = Field(default=30, ge=1, le=3650)
    track_inventory: bool = False


class OrderCreateInput(BaseModel):
    product_id: int = Field(gt=0)
    quantity: int = Field(default=1, ge=1, le=100)
    buyer_note: str = Field(default="", max_length=2000)


class OrderStatusInput(BaseModel):
    status: str = Field(pattern="^(processing|completed|cancelled)$")
    delivery_note: str = Field(default="", max_length=5000)


class CategoryInput(BaseModel):
    slug: str = Field(min_length=2, max_length=80, pattern="^[a-z0-9][a-z0-9_-]*$")
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=1000)
    is_active: bool = True
    sort_order: int = Field(default=0, ge=-100000, le=100000)


def get_approved_seller(db: Session, user_id: int):
    ensure_tables(db)
    seller = db.execute(text("""
        SELECT * FROM marketplace_sellers
        WHERE user_id=:uid
    """), {"uid": user_id}).mappings().first()

    if not seller:
        raise HTTPException(status_code=403, detail="Seller application is required")
    if seller["status"] != "approved":
        raise HTTPException(status_code=403, detail="Seller account is not approved")
    return seller


def validate_category(db: Session, slug: str):
    value = slug.strip().lower()
    row = db.execute(text("""
        SELECT slug FROM marketplace_categories
        WHERE slug=:slug AND is_active=1
    """), {"slug": value}).first()
    if not row:
        raise HTTPException(status_code=422, detail="دسته‌بندی انتخاب‌شده معتبر یا فعال نیست.")
    return value


def ensure_order_tables(db: Session):
    # The canonical financial migration creates these tables at startup.
    # Keep a defensive check here so API failures are explicit on old databases.
    required = {"marketplace_orders", "marketplace_order_items", "wallets", "wallet_transactions", "seller_settlements"}
    from sqlalchemy import inspect
    missing = required - set(inspect(db.get_bind()).get_table_names())
    if missing:
        raise HTTPException(status_code=503, detail="زیرساخت سفارش و کیف پول هنوز مهاجرت نشده است.")


def order_dict(row):
    return {
        "id": int(row["id"]),
        "user_id": int(row["user_id"]),
        "product_id": int(row["product_id"]),
        "product_name": row["product_name"],
        "quantity": int(row["quantity"]),
        "unit_price_toman": int(row["unit_price_toman"]),
        "total_toman": int(row["total_toman"]),
        "status": row["status"],
        "payment_status": row["payment_status"],
        "payment_method": row["payment_method"],
        "buyer_note": row["buyer_note"] or "",
        "delivery_note": row["delivery_note"] or "",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "completed_at": row["completed_at"],
    }


ORDER_SELECT = """
    SELECT o.*, oi.product_id, oi.quantity, oi.unit_price_toman,
           oi.seller_id, oi.seller_net_toman, p.name AS product_name,
           p.track_inventory
    FROM marketplace_orders o
    JOIN marketplace_order_items oi ON oi.order_id=o.id
    JOIN marketplace_products p ON p.id=oi.product_id
"""


@router.get("/api/marketplace/categories")
def list_categories(db: Session = Depends(get_db)):
    ensure_tables(db)
    rows = db.execute(text("""
        SELECT slug,name,description,sort_order
        FROM marketplace_categories WHERE is_active=1
        ORDER BY sort_order,id
    """)).mappings().all()
    return {"items": [dict(row) for row in rows]}


@router.get("/api/admin/marketplace/categories")
def admin_categories(admin: User = Depends(admin_required), db: Session = Depends(get_db)):
    ensure_tables(db)
    rows = db.execute(text("""
        SELECT id,slug,name,description,is_active,sort_order,created_at,updated_at
        FROM marketplace_categories ORDER BY sort_order,id
    """)).mappings().all()
    return {"items": [dict(row) for row in rows]}


@router.post("/api/admin/marketplace/categories", status_code=201)
def admin_create_category(data: CategoryInput, admin: User = Depends(admin_required), db: Session = Depends(get_db)):
    ensure_tables(db)
    try:
        result = db.execute(text("""
            INSERT INTO marketplace_categories(slug,name,description,is_active,sort_order,created_at,updated_at)
            VALUES(:slug,:name,:description,:active,:sort,:created,:updated)
        """), {"slug": data.slug.strip().lower(), "name": data.name.strip(),
               "description": data.description.strip(), "active": int(data.is_active),
               "sort": data.sort_order, "created": now_iso(), "updated": now_iso()})
        db.commit()
        return {"ok": True, "id": result.lastrowid}
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="شناسه این دسته‌بندی قبلاً ثبت شده است.") from exc


@router.put("/api/admin/marketplace/categories/{category_id}")
def admin_update_category(category_id: int, data: CategoryInput, admin: User = Depends(admin_required), db: Session = Depends(get_db)):
    ensure_tables(db)
    result = db.execute(text("""
        UPDATE marketplace_categories
        SET slug=:slug,name=:name,description=:description,is_active=:active,
            sort_order=:sort,updated_at=:updated
        WHERE id=:id
    """), {"slug": data.slug.strip().lower(), "name": data.name.strip(),
           "description": data.description.strip(), "active": int(data.is_active),
           "sort": data.sort_order, "updated": now_iso(), "id": category_id})
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(404, "Category not found")
    db.commit()
    return {"ok": True, "id": category_id}


@router.delete("/api/admin/marketplace/categories/{category_id}")
def admin_deactivate_category(category_id: int, admin: User = Depends(admin_required), db: Session = Depends(get_db)):
    ensure_tables(db)
    result = db.execute(text("""
        UPDATE marketplace_categories SET is_active=0,updated_at=:updated WHERE id=:id
    """), {"updated": now_iso(), "id": category_id})
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(404, "Category not found")
    db.commit()
    return {"ok": True, "id": category_id, "is_active": False}


@router.get("/api/marketplace/products")
def list_products(
    q: str = Query(default="", max_length=120),
    category: str = Query(default="", max_length=80),
    min_price: Optional[int] = Query(default=None, ge=0),
    max_price: Optional[int] = Query(default=None, ge=0),
    featured: Optional[bool] = None,
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=24, ge=1, le=100),
    db: Session = Depends(get_db),
):
    ensure_tables(db)

    conditions = ["p.is_active=1", "(p.seller_id IS NULL OR s.status='approved')"]
    params = {"offset": (page - 1) * limit, "limit": limit}

    if q.strip():
        conditions.append("(p.name LIKE :q OR p.description LIKE :q)")
        params["q"] = f"%{q.strip()}%"

    if category.strip():
        conditions.append("p.category=:category")
        params["category"] = category.strip()

    if min_price is not None:
        conditions.append("p.price_toman>=:min_price")
        params["min_price"] = min_price

    if max_price is not None:
        conditions.append("p.price_toman<=:max_price")
        params["max_price"] = max_price

    if featured is True:
        conditions.append("p.is_featured=1")

    where = " AND ".join(conditions)
    total = db.execute(text(f"""
        SELECT COUNT(*)
        FROM marketplace_products p
        LEFT JOIN marketplace_sellers s ON s.id=p.seller_id
        WHERE {where}
    """), params).scalar() or 0

    rows = db.execute(text(f"""
        {PRODUCT_SELECT}
        WHERE {where}
        ORDER BY p.is_featured DESC, p.sort_order ASC, p.created_at DESC
        LIMIT :limit OFFSET :offset
    """), params).mappings().all()

    return {
        "items": [product_dict(row) for row in rows],
        "total": int(total),
        "page": page,
        "limit": limit,
        "pages": (int(total) + limit - 1) // limit,
    }


@router.get("/api/marketplace/products/{product_id}")
def get_product(product_id: int, db: Session = Depends(get_db)):
    ensure_tables(db)
    row = db.execute(text(f"""
        {PRODUCT_SELECT}
        WHERE p.id=:id AND p.is_active=1
          AND (p.seller_id IS NULL OR s.status='approved')
    """), {"id": product_id}).mappings().first()

    if not row:
        raise HTTPException(status_code=404, detail="Product not found")
    return product_dict(row)


@router.post("/api/marketplace/seller/apply")
def apply_as_seller(
    data: SellerApplication,
    user: User = Depends(active_user),
    db: Session = Depends(get_db),
):
    ensure_tables(db)
    existing = db.execute(text("""
        SELECT * FROM marketplace_sellers WHERE user_id=:uid
    """), {"uid": user.id}).mappings().first()

    timestamp = now_iso()
    if existing:
        if existing["status"] == "approved":
            raise HTTPException(status_code=409, detail="Seller account is already approved")
        db.execute(text("""
            UPDATE marketplace_sellers
            SET display_name=:name, description=:description,
                status='pending', updated_at=:updated
            WHERE user_id=:uid
        """), {
            "name": data.display_name.strip(),
            "description": data.description.strip(),
            "updated": timestamp,
            "uid": user.id,
        })
    else:
        db.execute(text("""
            INSERT INTO marketplace_sellers
            (user_id, display_name, description, status,
             commission_percent, created_at, updated_at)
            VALUES (:uid, :name, :description, 'pending', 10, :created, :updated)
        """), {
            "uid": user.id,
            "name": data.display_name.strip(),
            "description": data.description.strip(),
            "created": timestamp,
            "updated": timestamp,
        })

    db.commit()
    return {"ok": True, "status": "pending", "message": "Seller application submitted for review"}


@router.get("/api/marketplace/seller/me")
def seller_profile(
    user: User = Depends(active_user),
    db: Session = Depends(get_db),
):
    ensure_tables(db)
    row = db.execute(text("""
        SELECT id, display_name, description, status, commission_percent,
               created_at, updated_at
        FROM marketplace_sellers WHERE user_id=:uid
    """), {"uid": user.id}).mappings().first()

    if not row:
        return {"is_seller": False, "status": "not_applied"}
    return {"is_seller": True, **dict(row)}


@router.get("/api/marketplace/seller/products")
def seller_products(
    user: User = Depends(active_user),
    db: Session = Depends(get_db),
):
    seller = get_approved_seller(db, user.id)
    rows = db.execute(text(f"""
        {PRODUCT_SELECT}
        WHERE p.seller_id=:sid
        ORDER BY p.created_at DESC
    """), {"sid": seller["id"]}).mappings().all()
    return {"items": [product_dict(row) for row in rows]}


@router.post("/api/marketplace/seller/products")
def seller_create_product(
    data: SellerProductInput,
    user: User = Depends(active_user),
    db: Session = Depends(get_db),
):
    seller = get_approved_seller(db, user.id)
    image_url = validate_image_url(data.image_url)
    timestamp = now_iso()

    result = db.execute(text("""
        INSERT INTO marketplace_products
        (seller_id, name, description, category, price_toman, inventory,
         image_url, is_active, is_featured, product_type, delivery_mode,
         delivery_instructions, duration_days, sort_order, track_inventory, created_at, updated_at)
        VALUES (:sid, :name, :description, :category, :price, :inventory,
                :image, :active, 0, :product_type, :delivery_mode,
                :delivery_instructions, :duration_days, 0, :track_inventory, :created, :updated)
    """), {
        "sid": seller["id"],
        "name": data.name.strip(),
        "description": data.description.strip(),
        "category": validate_category(db, data.category),
        "price": data.price_toman,
        "inventory": data.inventory,
        "image": image_url,
        "active": int(data.is_active),
        "product_type": data.product_type,
        "delivery_mode": data.delivery_mode,
        "delivery_instructions": data.delivery_instructions.strip(),
        "duration_days": data.duration_days,
        "track_inventory": int(data.track_inventory or data.product_type == "physical"),
        "created": timestamp,
        "updated": timestamp,
    })
    db.commit()
    return {"ok": True, "product_id": result.lastrowid}


@router.put("/api/marketplace/seller/products/{product_id}")
def seller_update_product(
    product_id: int,
    data: SellerProductInput,
    user: User = Depends(active_user),
    db: Session = Depends(get_db),
):
    seller = get_approved_seller(db, user.id)
    exists = db.execute(text("""
        SELECT id FROM marketplace_products
        WHERE id=:pid AND seller_id=:sid
    """), {"pid": product_id, "sid": seller["id"]}).first()

    if not exists:
        raise HTTPException(status_code=404, detail="Product not found")

    db.execute(text("""
        UPDATE marketplace_products
        SET name=:name, description=:description, category=:category,
            price_toman=:price, inventory=:inventory, image_url=:image,
            is_active=:active, product_type=:product_type,
            delivery_mode=:delivery_mode, delivery_instructions=:delivery_instructions,
            duration_days=:duration_days, track_inventory=:track_inventory, updated_at=:updated
        WHERE id=:pid AND seller_id=:sid
    """), {
        "name": data.name.strip(),
        "description": data.description.strip(),
        "category": validate_category(db, data.category),
        "price": data.price_toman,
        "inventory": data.inventory,
        "image": validate_image_url(data.image_url),
        "active": int(data.is_active),
        "product_type": data.product_type,
        "delivery_mode": data.delivery_mode,
        "delivery_instructions": data.delivery_instructions.strip(),
        "duration_days": data.duration_days,
        "track_inventory": int(data.track_inventory or data.product_type == "physical"),
        "updated": now_iso(),
        "pid": product_id,
        "sid": seller["id"],
    })
    db.commit()
    return {"ok": True, "product_id": product_id}


@router.post("/api/marketplace/orders", status_code=201)
def create_order(data: OrderCreateInput, user: User = Depends(active_user), db: Session = Depends(get_db)):
    ensure_tables(db)
    ensure_order_tables(db)
    from app.routers.billing import ensure_tables as ensure_billing_tables, ensure_wallet
    ensure_billing_tables(db)
    from app.services.referral_service import ensure_referral_tables
    ensure_referral_tables(db)

    product = db.execute(text(f"""
        {PRODUCT_SELECT}
        WHERE p.id=:id AND p.is_active=1
          AND (p.seller_id IS NULL OR s.status='approved')
    """), {"id": data.product_id}).mappings().first()
    if not product:
        raise HTTPException(404, "محصول پیدا نشد یا فعلاً قابل فروش نیست.")
    if int(product["price_toman"]) <= 0:
        raise HTTPException(400, "قیمت محصول هنوز توسط مدیر تعیین نشده است.")

    quantity = int(data.quantity)
    if bool(product["track_inventory"]):
        stock = db.execute(text("""
            UPDATE marketplace_products
            SET inventory=inventory-:quantity,updated_at=:updated
            WHERE id=:id AND is_active=1 AND inventory>=:quantity
        """), {"quantity": quantity, "updated": now_iso(), "id": data.product_id})
        if stock.rowcount != 1:
            db.rollback()
            raise HTTPException(409, "موجودی محصول کافی نیست.")

    total = int(product["price_toman"]) * quantity
    wallet = ensure_wallet(db, user.id)
    debited = db.execute(text("""
        UPDATE wallets SET balance_toman=balance_toman-:amount,updated_at=CURRENT_TIMESTAMP
        WHERE id=:id AND balance_toman>=:amount
    """), {"amount": total, "id": wallet["id"]})
    if debited.rowcount != 1:
        db.rollback()
        raise HTTPException(402, "موجودی کیف پول برای خرید کافی نیست.")

    seller_id = product["seller_id"]
    commission_percent = 0.0
    if seller_id:
        commission_percent = float(db.execute(text("SELECT commission_percent FROM marketplace_sellers WHERE id=:id"), {"id": seller_id}).scalar() or 0)
    commission = int(round(total * commission_percent / 100)) if seller_id else 0
    seller_net = max(0, total - commission) if seller_id else 0

    order_result = db.execute(text("""
        INSERT INTO marketplace_orders(user_id,total_toman,status,payment_status,payment_method,buyer_note,created_at,updated_at)
        VALUES(:uid,:total,'pending','paid','wallet',:note,:created,:updated)
    """), {"uid": user.id, "total": total, "note": data.buyer_note.strip(),
           "created": now_iso(), "updated": now_iso()})
    order_id = int(order_result.lastrowid)
    db.execute(text("""
        INSERT INTO marketplace_order_items(order_id,product_id,seller_id,quantity,unit_price_toman,commission_toman,seller_net_toman)
        VALUES(:order,:product,:seller,:quantity,:unit,:commission,:net)
    """), {"order": order_id, "product": data.product_id, "seller": seller_id,
           "quantity": quantity, "unit": int(product["price_toman"]),
           "commission": commission, "net": seller_net})
    db.execute(text("""
        INSERT INTO wallet_transactions(wallet_id,user_id,amount_toman,transaction_type,status,reference,description)
        VALUES(:wallet,:uid,:amount,'marketplace_purchase','completed',:reference,:description)
    """), {"wallet": wallet["id"], "uid": user.id, "amount": -total,
           "reference": f"ORDER-{order_id}", "description": f"Marketplace order #{order_id}: {product['name']}"})
    db.commit()
    return {"ok": True, "order_id": order_id, "total_toman": total,
            "payment_status": "paid", "status": "pending",
            "message": "پرداخت از کیف پول انجام شد؛ سفارش برای تحویل ثبت شد."}


@router.get("/api/marketplace/orders")
def my_orders(user: User = Depends(active_user), db: Session = Depends(get_db)):
    ensure_tables(db)
    ensure_order_tables(db)
    rows = db.execute(text(f"""{ORDER_SELECT} WHERE o.user_id=:uid ORDER BY o.id DESC LIMIT 200"""), {"uid": user.id}).mappings().all()
    return {"items": [order_dict(row) for row in rows]}


@router.get("/api/marketplace/orders/{order_id}")
def get_my_order(order_id: int, user: User = Depends(active_user), db: Session = Depends(get_db)):
    ensure_tables(db)
    ensure_order_tables(db)
    row = db.execute(text(f"""{ORDER_SELECT} WHERE o.id=:id AND o.user_id=:uid"""), {"id": order_id, "uid": user.id}).mappings().first()
    if not row:
        raise HTTPException(404, "Order not found")
    return order_dict(row)


def _change_order_status(db: Session, order_id: int, data: OrderStatusInput, admin_id: int, seller_id: int | None = None):
    ensure_order_tables(db)
    row = db.execute(text(f"""{ORDER_SELECT} WHERE o.id=:id"""), {"id": order_id}).mappings().first()
    if not row:
        raise HTTPException(404, "Order not found")
    if seller_id is not None and row["seller_id"] != seller_id:
        raise HTTPException(404, "Order not found")
    if row["status"] in {"completed", "cancelled"}:
        raise HTTPException(409, "Order is already finalized")

    now = now_iso()
    if data.status == "cancelled":
        if row["payment_status"] == "paid":
            from app.routers.billing import ensure_wallet
            wallet = ensure_wallet(db, int(row["user_id"]))
            db.execute(text("""
                UPDATE wallets SET balance_toman=balance_toman+:amount,updated_at=CURRENT_TIMESTAMP
                WHERE id=:id
            """), {"amount": int(row["total_toman"]), "id": wallet["id"]})
            db.execute(text("""
                INSERT INTO wallet_transactions(wallet_id,user_id,amount_toman,transaction_type,status,reference,description)
                VALUES(:wallet,:uid,:amount,'marketplace_refund','completed',:reference,:description)
            """), {"wallet": wallet["id"], "uid": row["user_id"], "amount": int(row["total_toman"]),
                   "reference": f"ORDER-REFUND-{order_id}", "description": f"Refund for order #{order_id}"})
        if row["track_inventory"]:
            db.execute(text("""
                UPDATE marketplace_products SET inventory=inventory+:quantity,updated_at=:updated WHERE id=:product
            """), {"quantity": int(row["quantity"]), "updated": now, "product": row["product_id"]})
        db.execute(text("""
            UPDATE marketplace_orders SET status='cancelled',payment_status='refunded',updated_at=:updated WHERE id=:id
        """), {"updated": now, "id": order_id})
        return

    if data.status == "completed":
        db.execute(text("""
            UPDATE marketplace_orders SET status='completed',delivery_note=:note,
                completed_at=:completed,updated_at=:updated WHERE id=:id
        """), {"note": data.delivery_note.strip(), "completed": now, "updated": now, "id": order_id})
        buyer = db.get(User, int(row["user_id"]))
        if buyer:
            from app.services.referral_service import award_purchase_rewards
            award_purchase_rewards(db, buyer, int(row["total_toman"]), f"ORDER-{order_id}",
                                   description=f"Marketplace order #{order_id}")
            from app.services.automation_service import emit_event
            emit_event(db, "marketplace_order_completed", buyer, f"ORDER-COMPLETED-{order_id}",
                       {"amount": int(row["total_toman"]), "order_id": order_id})
        if row["seller_id"]:
            existing = db.execute(text("SELECT id FROM seller_settlements WHERE order_id=:id"), {"id": order_id}).first()
            if not existing:
                db.execute(text("""
                    INSERT INTO seller_settlements(seller_id,order_id,amount_toman,status,created_at)
                    VALUES(:seller,:order,:amount,'pending',:created)
                """), {"seller": row["seller_id"], "order": order_id,
                       "amount": int(row["seller_net_toman"]), "created": now})
        return

    db.execute(text("""
        UPDATE marketplace_orders SET status='processing',delivery_note=:note,updated_at=:updated WHERE id=:id
    """), {"note": data.delivery_note.strip(), "updated": now, "id": order_id})


@router.get("/api/marketplace/seller/orders")
def seller_orders(user: User = Depends(active_user), db: Session = Depends(get_db)):
    seller = get_approved_seller(db, user.id)
    ensure_order_tables(db)
    rows = db.execute(text(f"""{ORDER_SELECT} WHERE oi.seller_id=:seller ORDER BY o.id DESC LIMIT 200"""), {"seller": seller["id"]}).mappings().all()
    return {"items": [order_dict(row) for row in rows]}


@router.put("/api/marketplace/seller/orders/{order_id}")
def seller_update_order(order_id: int, data: OrderStatusInput, user: User = Depends(active_user), db: Session = Depends(get_db)):
    seller = get_approved_seller(db, user.id)
    try:
        _change_order_status(db, order_id, data, user.id, seller_id=int(seller["id"]))
        db.commit()
        return {"ok": True, "order_id": order_id, "status": data.status}
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        raise HTTPException(500, "Seller order update failed") from exc


@router.get("/api/admin/marketplace/orders")
def admin_marketplace_orders(status: str = Query(default="", max_length=30), admin: User = Depends(admin_required), db: Session = Depends(get_db)):
    ensure_tables(db)
    ensure_order_tables(db)
    condition = "WHERE o.status=:status" if status else ""
    rows = db.execute(text(f"""{ORDER_SELECT} JOIN users u ON u.id=o.user_id {condition} ORDER BY o.id DESC LIMIT 500"""), {"status": status}).mappings().all()
    return {"items": [order_dict(row) for row in rows]}


@router.put("/api/admin/marketplace/orders/{order_id}")
def admin_update_marketplace_order(order_id: int, data: OrderStatusInput, admin: User = Depends(admin_required), db: Session = Depends(get_db)):
    try:
        _change_order_status(db, order_id, data, admin.id)
        db.commit()
        return {"ok": True, "order_id": order_id, "status": data.status}
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        raise HTTPException(500, "Order update failed") from exc


@router.get("/api/admin/marketplace/sellers")
def admin_sellers(
    status: str = Query(default="", pattern="^(|pending|approved|rejected)$"),
    admin: User = Depends(admin_required),
    db: Session = Depends(get_db),
):
    ensure_tables(db)
    query = """
        SELECT s.*, u.email, u.username, u.full_name
        FROM marketplace_sellers s
        JOIN users u ON u.id=s.user_id
    """
    params = {}
    if status:
        query += " WHERE s.status=:status"
        params["status"] = status
    query += " ORDER BY s.created_at DESC"

    rows = db.execute(text(query), params).mappings().all()
    return {"items": [dict(row) for row in rows], "total": len(rows)}


@router.put("/api/admin/marketplace/sellers/{seller_id}/status")
def admin_update_seller(
    seller_id: int,
    data: SellerStatusInput,
    admin: User = Depends(admin_required),
    db: Session = Depends(get_db),
):
    ensure_tables(db)
    result = db.execute(text("""
        UPDATE marketplace_sellers
        SET status=:status, commission_percent=:commission, updated_at=:updated
        WHERE id=:id
    """), {
        "status": data.status,
        "commission": data.commission_percent,
        "updated": now_iso(),
        "id": seller_id,
    })
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Seller not found")
    db.commit()
    return {
        "ok": True,
        "seller_id": seller_id,
        "status": data.status,
        "commission_percent": data.commission_percent,
    }


@router.get("/api/admin/marketplace/products")
def admin_products(
    q: str = Query(default="", max_length=120),
    db: Session = Depends(get_db),
    admin: User = Depends(admin_required),
):
    ensure_tables(db)
    params = {}
    where = ""
    if q.strip():
        where = "WHERE p.name LIKE :q OR p.description LIKE :q"
        params["q"] = f"%{q.strip()}%"

    rows = db.execute(text(f"""
        {PRODUCT_SELECT}
        {where}
        ORDER BY p.created_at DESC
        LIMIT 500
    """), params).mappings().all()
    return {"items": [product_dict(row) for row in rows], "total": len(rows)}


@router.post("/api/admin/marketplace/products")
def admin_create_product(
    data: ProductInput,
    admin: User = Depends(admin_required),
    db: Session = Depends(get_db),
):
    ensure_tables(db)
    timestamp = now_iso()
    result = db.execute(text("""
        INSERT INTO marketplace_products
        (seller_id, name, description, category, price_toman, inventory,
         image_url, is_active, is_featured, product_type, delivery_mode,
         delivery_instructions, duration_days, sort_order, track_inventory, created_at, updated_at)
        VALUES (NULL, :name, :description, :category, :price, :inventory,
                :image, :active, :featured, :product_type, :delivery_mode,
                :delivery_instructions, :duration_days, :sort_order, :track_inventory, :created, :updated)
    """), {
        "name": data.name.strip(),
        "description": data.description.strip(),
        "category": validate_category(db, data.category),
        "price": data.price_toman,
        "inventory": data.inventory,
        "image": validate_image_url(data.image_url),
        "active": int(data.is_active),
        "featured": int(data.is_featured),
        "product_type": data.product_type,
        "delivery_mode": data.delivery_mode,
        "delivery_instructions": data.delivery_instructions.strip(),
        "duration_days": data.duration_days,
        "sort_order": data.sort_order,
        "track_inventory": int(data.track_inventory or data.product_type == "physical"),
        "created": timestamp,
        "updated": timestamp,
    })
    db.commit()
    return {"ok": True, "product_id": result.lastrowid}


@router.put("/api/admin/marketplace/products/{product_id}")
def admin_update_product(
    product_id: int,
    data: ProductInput,
    admin: User = Depends(admin_required),
    db: Session = Depends(get_db),
):
    ensure_tables(db)
    result = db.execute(text("""
        UPDATE marketplace_products
        SET name=:name, description=:description, category=:category,
            price_toman=:price, inventory=:inventory, image_url=:image,
            is_active=:active, is_featured=:featured, product_type=:product_type,
            delivery_mode=:delivery_mode, delivery_instructions=:delivery_instructions,
            duration_days=:duration_days, sort_order=:sort_order,
            track_inventory=:track_inventory, updated_at=:updated
        WHERE id=:id
    """), {
        "name": data.name.strip(),
        "description": data.description.strip(),
        "category": validate_category(db, data.category),
        "price": data.price_toman,
        "inventory": data.inventory,
        "image": validate_image_url(data.image_url),
        "active": int(data.is_active),
        "featured": int(data.is_featured),
        "product_type": data.product_type,
        "delivery_mode": data.delivery_mode,
        "delivery_instructions": data.delivery_instructions.strip(),
        "duration_days": data.duration_days,
        "sort_order": data.sort_order,
        "track_inventory": int(data.track_inventory or data.product_type == "physical"),
        "updated": now_iso(),
        "id": product_id,
    })
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Product not found")
    db.commit()
    return {"ok": True, "product_id": product_id}


@router.delete("/api/admin/marketplace/products/{product_id}")
def admin_deactivate_product(
    product_id: int,
    admin: User = Depends(admin_required),
    db: Session = Depends(get_db),
):
    ensure_tables(db)
    result = db.execute(text("""
        UPDATE marketplace_products
        SET is_active=0, updated_at=:updated
        WHERE id=:id
    """), {"updated": now_iso(), "id": product_id})

    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Product not found")

    db.commit()
    return {"ok": True, "product_id": product_id, "is_active": False}
