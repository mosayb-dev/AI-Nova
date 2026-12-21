import secrets
from datetime import datetime, timezone

from sqlalchemy import text


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def ensure_referral_tables(db):
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS referral_rewards (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            referrer_user_id INTEGER NOT NULL,
            referred_user_id INTEGER NOT NULL UNIQUE,
            reward_toman INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'completed',
            reference TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL
        )
    """))
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS loyalty_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            points INTEGER NOT NULL,
            transaction_type TEXT NOT NULL,
            reference TEXT NOT NULL UNIQUE,
            description TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
    """))
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS platform_settings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            setting_key VARCHAR(120) NOT NULL UNIQUE,
            setting_value TEXT NOT NULL DEFAULT '',
            updated_by INTEGER,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """))
    db.execute(text("""
        INSERT OR IGNORE INTO platform_settings(setting_key,setting_value)
        VALUES('referral_reward_toman','0'),('loyalty_rate_percent','0')
    """))
    db.execute(text("""
        CREATE UNIQUE INDEX IF NOT EXISTS ix_users_referral_code ON users(referral_code)
    """))
    db.execute(text("""
        UPDATE users SET referral_code='NOVA' || printf('%08d',id)
        WHERE referral_code IS NULL OR referral_code=''
    """))


def get_setting(db, key, default=0):
    value = db.execute(text("SELECT setting_value FROM platform_settings WHERE setting_key=:key"),
                       {"key": key}).scalar()
    try:
        return int(value)
    except (TypeError, ValueError):
        return int(default)


def ensure_user_referral_code(db, user):
    if not user.referral_code:
        user.referral_code = "NOVA" + secrets.token_hex(4).upper()
        db.flush()
    return user.referral_code


def award_purchase_rewards(db, user, amount_toman, reference, description="Purchase reward"):
    """Apply one referral reward and loyalty points for a completed purchase."""
    ensure_referral_tables(db)
    amount = max(0, int(amount_toman or 0))
    if amount <= 0:
        return {"referral_reward_toman": 0, "loyalty_points": 0}

    referral_reward = 0
    if user.referred_by_id:
        existing = db.execute(text("SELECT id FROM referral_rewards WHERE referred_user_id=:uid"),
                              {"uid": user.id}).first()
        configured_reward = get_setting(db, "referral_reward_toman", 0)
        if not existing and configured_reward > 0:
            db.execute(text("""
                INSERT INTO wallets(user_id,balance_toman)
                VALUES(:uid,0) ON CONFLICT(user_id) DO NOTHING
            """), {"uid": int(user.referred_by_id)})
            referrer_wallet_id = db.execute(
                text("SELECT id FROM wallets WHERE user_id=:uid"),
                {"uid": int(user.referred_by_id)},
            ).scalar_one()
            db.execute(text("""
                UPDATE wallets SET balance_toman=balance_toman+:amount,updated_at=CURRENT_TIMESTAMP
                WHERE id=:wallet
            """), {"amount": configured_reward, "wallet": referrer_wallet_id})
            reward_reference = f"REF-{user.id}"
            db.execute(text("""
                INSERT INTO wallet_transactions(wallet_id,user_id,amount_toman,transaction_type,status,reference,description)
                VALUES(:wallet,:uid,:amount,'referral_reward','completed',:reference,:description)
            """), {"wallet": referrer_wallet_id, "uid": user.referred_by_id,
                   "amount": configured_reward, "reference": reward_reference,
                   "description": f"Referral reward for user #{user.id}"})
            db.execute(text("""
                INSERT INTO referral_rewards(referrer_user_id,referred_user_id,reward_toman,status,reference,created_at)
                VALUES(:referrer,:referred,:reward,'completed',:reference,:created)
            """), {"referrer": user.referred_by_id, "referred": user.id,
                   "reward": configured_reward, "reference": reward_reference, "created": now_iso()})
            referral_reward = configured_reward

    rate = get_setting(db, "loyalty_rate_percent", 0)
    points = (amount * rate) // 10000 if rate > 0 else 0
    if points > 0:
        loyalty_reference = f"LOYALTY-{reference}"
        db.execute(text("""
            INSERT OR IGNORE INTO loyalty_transactions(user_id,points,transaction_type,reference,description,created_at)
            VALUES(:uid,:points,'purchase_reward',:reference,:description,:created)
        """), {"uid": user.id, "points": points, "reference": loyalty_reference,
               "description": description[:500], "created": now_iso()})

    return {"referral_reward_toman": referral_reward, "loyalty_points": points}
