from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session
import jwt
import secrets
import time
from collections import defaultdict, deque

from app.config import SECRET_KEY, JWT_ALGORITHM
from app.database import get_db
from app.models import User
from app.schemas import RegisterInput, LoginInput, UserOutput
from app.security import (
    hash_password, verify_password, create_access_token
)

router = APIRouter(prefix="/api/auth", tags=["Authentication"])
bearer = HTTPBearer(auto_error=False)
_login_attempts = defaultdict(deque)
_register_attempts = defaultdict(deque)
_LOGIN_WINDOW_SECONDS = 900
_LOGIN_MAX_ATTEMPTS = 10
_REGISTER_WINDOW_SECONDS = 3600
_REGISTER_MAX_ATTEMPTS = 8


def _login_key(request: Request):
    key = request.client.host if request.client else "unknown"
    now = time.monotonic()
    attempts = _login_attempts[key]
    while attempts and now - attempts[0] > _LOGIN_WINDOW_SECONDS:
        attempts.popleft()
    if len(attempts) >= _LOGIN_MAX_ATTEMPTS:
        raise HTTPException(status_code=429, detail="تعداد تلاش‌های ورود بیش از حد مجاز است. کمی بعد دوباره تلاش کنید.")
    return key


def _record_login_failure(key: str):
    _login_attempts[key].append(time.monotonic())


def current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db)
):
    if not credentials or not SECRET_KEY:
        raise HTTPException(status_code=401, detail="Authentication required")

    try:
        payload = jwt.decode(
            credentials.credentials,
            SECRET_KEY,
            algorithms=[JWT_ALGORITHM]
        )
        user_id = int(payload["sub"])
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    user = db.get(User, user_id)
    if not user or user.status != "active":
        raise HTTPException(status_code=401, detail="User unavailable")

    return user


@router.post("/register", status_code=201)
def register(data: RegisterInput, request: Request, db: Session = Depends(get_db)):
    client_ip = request.client.host if request.client else "unknown"
    now = time.monotonic()
    attempts = _register_attempts[client_ip]
    while attempts and now - attempts[0] > _REGISTER_WINDOW_SECONDS:
        attempts.popleft()
    if len(attempts) >= _REGISTER_MAX_ATTEMPTS:
        raise HTTPException(status_code=429, detail="تعداد درخواست‌های ثبت‌نام از این اتصال زیاد است. بعداً دوباره تلاش کن.")
    attempts.append(now)
    email = str(data.email).lower()

    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(status_code=409, detail="Email already registered")

    user = User(
        email=email,
        full_name=data.full_name.strip(),
        password_hash=hash_password(data.password),
        referral_code="NOVA" + secrets.token_hex(4).upper(),
    )

    db.add(user)
    db.commit()
    db.refresh(user)
    from app.services.automation_service import emit_event
    emit_event(db, "user_registered", user, f"USER-REGISTERED-{user.id}")
    db.commit()

    return {
        "user": UserOutput.model_validate(user),
        "access_token": create_access_token(user.id),
        "token_type": "bearer"
    }


@router.post("/login")
def login(data: LoginInput, request: Request, db: Session = Depends(get_db)):
    rate_key = _login_key(request)
    email = str(data.email).lower()
    user = db.scalar(select(User).where(User.email == email))

    if (
        not user
        or not user.password_hash
        or not verify_password(data.password, user.password_hash)
        or user.status != "active"
    ):
        _record_login_failure(rate_key)
        raise HTTPException(
            status_code=401,
            detail="Incorrect email or password"
        )

    _login_attempts[rate_key].clear()
    return {
        "user": UserOutput.model_validate(user),
        "access_token": create_access_token(user.id),
        "token_type": "bearer"
    }


@router.get("/me", response_model=UserOutput)
def me(user: User = Depends(current_user)):
    return user