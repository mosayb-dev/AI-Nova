from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text
)
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    mapped_column,
    relationship
)


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)

    telegram_id: Mapped[int | None] = mapped_column(
        Integer,
        unique=True,
        index=True,
        nullable=True
    )

    username: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True
    )

    full_name: Mapped[str] = mapped_column(
        String(200),
        default=""
    )

    email: Mapped[str | None] = mapped_column(
        String(320),
        unique=True,
        index=True,
        nullable=True
    )

    password_hash: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True
    )

    status: Mapped[str] = mapped_column(
        String(30),
        default="active",
        index=True
    )

    role: Mapped[str] = mapped_column(
        String(30),
        default="user",
        index=True
    )

    referral_code: Mapped[str | None] = mapped_column(
        String(16),
        unique=True,
        index=True,
        nullable=True,
    )

    referred_by_id: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        index=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now
    )

    tickets: Mapped[list["Ticket"]] = relationship(
        back_populates="user"
    )

    sessions: Mapped[list["ChatSession"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan"
    )


class Plan(Base):
    __tablename__ = "plans"

    id: Mapped[int] = mapped_column(primary_key=True)

    code: Mapped[str] = mapped_column(
        String(50),
        unique=True,
        index=True
    )

    name: Mapped[str] = mapped_column(String(100))

    description: Mapped[str] = mapped_column(
        Text,
        default=""
    )

    price_toman: Mapped[int] = mapped_column(
        Integer,
        default=0
    )

    daily_message_limit: Mapped[int] = mapped_column(
        Integer,
        default=50
    )

    duration_days: Mapped[int] = mapped_column(
        Integer,
        default=30
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True
    )


class Ticket(Base):
    __tablename__ = "tickets"

    id: Mapped[int] = mapped_column(primary_key=True)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"),
        index=True
    )

    message: Mapped[str] = mapped_column(Text)

    status: Mapped[str] = mapped_column(
        String(30),
        default="open",
        index=True
    )

    admin_reply: Mapped[str | None] = mapped_column(
        Text,
        nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now
    )

    user: Mapped["User"] = relationship(
        back_populates="tickets"
    )


class UsageRecord(Base):
    __tablename__ = "usage_records"

    id: Mapped[int] = mapped_column(primary_key=True)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"),
        index=True
    )

    provider: Mapped[str] = mapped_column(
        String(50),
        default="unknown",
        index=True
    )

    model: Mapped[str] = mapped_column(
        String(100),
        default="unknown"
    )

    modality: Mapped[str] = mapped_column(
        String(30),
        default="text"
    )

    input_units: Mapped[int] = mapped_column(
        Integer,
        default=0
    )

    output_units: Mapped[int] = mapped_column(
        Integer,
        default=0
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        index=True
    )


class Subscription(Base):
    __tablename__ = "subscriptions"

    id: Mapped[int] = mapped_column(primary_key=True)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"),
        index=True
    )

    plan_id: Mapped[int] = mapped_column(
        ForeignKey("plans.id")
    )

    status: Mapped[str] = mapped_column(
        String(30),
        default="active",
        index=True
    )

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now
    )

    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        index=True
    )

    amount_paid: Mapped[int] = mapped_column(
        Integer,
        default=0
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now
    )


class ProviderSetting(Base):
    __tablename__ = "provider_settings"

    id: Mapped[int] = mapped_column(primary_key=True)

    provider: Mapped[str] = mapped_column(
        String(40),
        unique=True,
        index=True
    )

    enabled: Mapped[bool] = mapped_column(
        Boolean,
        default=False
    )

    model: Mapped[str] = mapped_column(
        String(160),
        default=""
    )

    priority: Mapped[int] = mapped_column(
        Integer,
        default=0
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now
    )


class ChatSession(Base):
    __tablename__ = "chat_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"),
        index=True
    )

    title: Mapped[str] = mapped_column(
        String(180),
        default="گفت‌وگوی جدید"
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        index=True
    )

    user: Mapped["User"] = relationship(
        back_populates="sessions"
    )

    messages: Mapped[list["ChatMessage"]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="ChatMessage.id"
    )


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id: Mapped[int] = mapped_column(primary_key=True)

    session_id: Mapped[int] = mapped_column(
        ForeignKey("chat_sessions.id"),
        index=True
    )

    role: Mapped[str] = mapped_column(String(20))

    content: Mapped[str] = mapped_column(Text)

    provider: Mapped[str | None] = mapped_column(
        String(40),
        nullable=True
    )

    model: Mapped[str | None] = mapped_column(
        String(160),
        nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now
    )

    session: Mapped["ChatSession"] = relationship(
        back_populates="messages"
    )