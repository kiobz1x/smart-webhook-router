"""Camada de acesso a dados para o histórico de mensagens."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import MessageRecord


def get_recent_messages(db: Session, session_id: str, limit: int = 6) -> list[MessageRecord]:
    """Recupera as últimas `limit` mensagens da sessão em ordem cronológica."""
    stmt = (
        select(MessageRecord)
        .where(MessageRecord.session_id == session_id)
        .order_by(MessageRecord.id.desc())
        .limit(limit)
    )
    records = list(db.scalars(stmt).all())
    records.reverse()
    return records


def save_message(
    db: Session,
    *,
    session_id: str,
    channel: str,
    role: str,
    content: str,
    route_used: str | None = None,
) -> MessageRecord:
    """Persiste uma mensagem no banco de dados."""
    record = MessageRecord(
        session_id=session_id,
        channel=channel,
        role=role,
        content=content,
        route_used=route_used,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record
