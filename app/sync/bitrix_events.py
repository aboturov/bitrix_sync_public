import hashlib
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.db.models import IncomingEvent, PollingOffset
from app.db.session import session_scope
from app.sync.bitrix_messages import format_bitrix_message_for_telegram, parse_bitrix_message_event

BITRIX_SOURCE = "bitrix"
BITRIX_OFFSET_SOURCE = "bitrix:im.v2.Event.get"


def extract_bitrix_event_key(event: dict[str, Any]) -> str:
    event_type = event.get("type")
    event_id = event.get("eventId")
    if event_type is not None and event_id is not None:
        return f"event:{event_type}:{event_id}"

    event_id = event.get("id") or event.get("ID")
    if event_id is not None:
        return f"id:{event_id}"

    event_name = event.get("eventName") or event.get("event") or event.get("EVENT_NAME")
    message = event.get("message")
    if isinstance(message, dict):
        message_id = message.get("id") or message.get("ID")
        if event_name and message_id is not None:
            return f"message:{event_name}:{message_id}"

    payload = json.dumps(event, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    payload_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return f"payload:{payload_hash}"


def extract_bitrix_offset(event: dict[str, Any]) -> str | None:
    event_id = event.get("eventId")
    if event_id is not None:
        return str(event_id)

    for key in ("offset", "OFFSET"):
        value = event.get(key)
        if value is not None:
            return str(value)

    params = event.get("params")
    if isinstance(params, dict):
        value = params.get("offset") or params.get("OFFSET")
        if value is not None:
            return str(value)

    return None


class BitrixEventStore:
    async def get_offset(self) -> str | None:
        async with session_scope() as session:
            result = await session.execute(
                select(PollingOffset.offset).where(PollingOffset.source == BITRIX_OFFSET_SOURCE)
            )
            return result.scalar_one_or_none()

    async def record_bitrix_event(self, event: dict[str, Any]) -> None:
        event_key = extract_bitrix_event_key(event)
        async with session_scope() as session:
            statement = (
                insert(IncomingEvent)
                .values(
                    source=BITRIX_SOURCE,
                    event_key=event_key,
                    payload=event,
                    status="received",
                )
                .on_conflict_do_nothing(
                    constraint="uq_incoming_events_source_key",
                )
            )
            await session.execute(statement)

    async def save_offset(self, offset: str) -> None:
        async with session_scope() as session:
            statement = (
                insert(PollingOffset)
                .values(source=BITRIX_OFFSET_SOURCE, offset=offset)
                .on_conflict_do_update(
                    index_elements=[PollingOffset.source],
                    set_={"offset": offset},
                )
            )
            await session.execute(statement)

    async def find_original_text(
        self,
        *,
        bitrix_chat_id: str,
        bitrix_message_id: str,
        self_user_id: str = "",
    ) -> str | None:
        async with session_scope() as session:
            result = await session.execute(
                select(IncomingEvent.payload)
                .where(IncomingEvent.source == BITRIX_SOURCE)
                .order_by(IncomingEvent.id.desc())
            )
            for payload in result.scalars():
                if not isinstance(payload, dict):
                    continue
                message = parse_bitrix_message_event(payload)
                if message is None or message.is_delete or not message.text:
                    continue
                if message.chat_id == bitrix_chat_id and message.message_id == bitrix_message_id:
                    return format_bitrix_message_for_telegram(
                        message,
                        self_user_id=self_user_id,
                    )
            return None
