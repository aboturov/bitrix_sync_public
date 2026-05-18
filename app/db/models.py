from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class IncomingEvent(Base):
    __tablename__ = "incoming_events"
    __table_args__ = (
        UniqueConstraint("source", "event_key", name="uq_incoming_events_source_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    event_key: Mapped[str] = mapped_column(String(255), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="received")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ChatMapping(Base):
    __tablename__ = "chat_mappings"
    __table_args__ = (
        UniqueConstraint("bitrix_chat_id", name="uq_chat_mappings_bitrix_chat_id"),
        UniqueConstraint(
            "telegram_chat_id",
            "telegram_topic_id",
            name="uq_chat_mappings_telegram_chat_topic",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    bitrix_chat_id: Mapped[str] = mapped_column(String(255), nullable=False)
    bitrix_dialog_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    telegram_chat_id: Mapped[str] = mapped_column(String(255), nullable=False)
    telegram_topic_id: Mapped[int] = mapped_column(nullable=False)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


class MessageLink(Base):
    __tablename__ = "message_links"
    __table_args__ = (
        UniqueConstraint(
            "bitrix_chat_id",
            "bitrix_message_id",
            name="uq_message_links_bitrix_message",
        ),
        UniqueConstraint(
            "telegram_chat_id",
            "telegram_message_id",
            name="uq_message_links_telegram_message",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    direction: Mapped[str] = mapped_column(String(32), nullable=False)
    bitrix_chat_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    bitrix_message_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    telegram_chat_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    telegram_topic_id: Mapped[int | None] = mapped_column(nullable=True)
    telegram_message_id: Mapped[int | None] = mapped_column(nullable=True)
    source_user_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PollingOffset(Base):
    __tablename__ = "polling_offsets"

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    offset: Mapped[str] = mapped_column(String(255), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )
