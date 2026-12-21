from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, desc
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Ticket, User
from app.routers.auth import current_user

router = APIRouter(prefix="/api/support", tags=["Support"])


class TicketCreateInput(BaseModel):
    subject: str = Field(min_length=4, max_length=160)
    message: str = Field(min_length=10, max_length=5000)


@router.post("/tickets", status_code=201)
def create_ticket(data: TicketCreateInput, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.status != "active":
        raise HTTPException(status_code=403, detail="حساب کاربری فعال نیست.")
    ticket = Ticket(user_id=user.id, message=f"موضوع: {data.subject.strip()}\n\n{data.message.strip()}", status="open")
    db.add(ticket)
    db.commit()
    db.refresh(ticket)
    return {"id": ticket.id, "status": ticket.status, "created_at": ticket.created_at.isoformat() if ticket.created_at else None}


@router.get("/tickets")
def list_tickets(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(Ticket).where(Ticket.user_id == user.id).order_by(desc(Ticket.created_at)).limit(100)).all()
    return {"items": [{"id": row.id, "message": row.message, "status": row.status,
        "reply": row.admin_reply or "", "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None} for row in rows]}
