from typing import Protocol

from app.sync.bitrix_events import extract_bitrix_offset
from app.sync.bitrix_messages import (
    format_bitrix_message_for_telegram,
    format_deleted_bitrix_message_for_telegram,
    parse_bitrix_message_event,
)


class BitrixPollingClient(Protocol):
    async def im_event_subscribe(self) -> dict: ...

    async def im_event_get(self, *, offset: str | None = None) -> list[dict]: ...


class BitrixPollingStore(Protocol):
    async def get_offset(self) -> str | None: ...

    async def record_bitrix_event(self, event: dict) -> None: ...

    async def save_offset(self, offset: str) -> None: ...

    async def find_original_text(
        self,
        *,
        bitrix_chat_id: str,
        bitrix_message_id: str,
        self_user_id: str = "",
    ) -> str | None: ...


class BitrixMessageProcessor(Protocol):
    async def forward_new_message(self, message) -> None: ...

    async def edit_existing_message(
        self,
        message,
        *,
        text: str,
        parse_mode: str | None = None,
    ) -> None: ...


class BitrixPoller:
    def __init__(
        self,
        *,
        client: BitrixPollingClient,
        store: BitrixPollingStore,
        message_processor: BitrixMessageProcessor | None = None,
        self_user_id: str = "",
    ) -> None:
        self._client = client
        self._store = store
        self._message_processor = message_processor
        self._self_user_id = self_user_id
        self._subscribed = False

    async def poll_once(self) -> dict[str, int | str | None]:
        if not self._subscribed:
            await self._client.im_event_subscribe()
            self._subscribed = True

        current_offset = await self._store.get_offset()
        events = await self._client.im_event_get(offset=current_offset)

        latest_offset: str | None = None
        recorded = 0
        for event in events:
            await self._store.record_bitrix_event(event)
            recorded += 1
            await self._process_bitrix_message_event(event)
            event_offset = extract_bitrix_offset(event)
            if event_offset is not None:
                latest_offset = event_offset

        if latest_offset is not None:
            await self._store.save_offset(latest_offset)

        return {"fetched": len(events), "recorded": recorded, "offset": latest_offset}

    async def _process_bitrix_message_event(self, event: dict) -> None:
        if self._message_processor is None:
            return

        message = parse_bitrix_message_event(event)
        if message is None:
            return

        if message.is_add:
            await self._message_processor.forward_new_message(message)
            return

        if message.is_update:
            text = format_bitrix_message_for_telegram(message, self_user_id=self._self_user_id)
            text = _append_attachment_note(text, len(message.attachments))
            await self._message_processor.edit_existing_message(message, text=text)
            return

        if message.is_delete:
            original_text = await self._store.find_original_text(
                bitrix_chat_id=message.chat_id,
                bitrix_message_id=message.message_id,
                self_user_id=self._self_user_id,
            )
            await self._message_processor.edit_existing_message(
                message,
                text=format_deleted_bitrix_message_for_telegram(original_text or message.text),
                parse_mode="HTML",
            )


def _append_attachment_note(text: str, attachment_count: int) -> str:
    if attachment_count <= 0:
        return text
    note = f"📎 {attachment_count} {_file_word(attachment_count)}"
    text = text.rstrip()
    if not text:
        return note
    return f"{text}\n\n{note}"


def _file_word(count: int) -> str:
    if count % 10 == 1 and count % 100 != 11:
        return "файл"
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return "файла"
    return "файлов"
