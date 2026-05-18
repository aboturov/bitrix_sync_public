import base64
import hashlib
import json
from dataclasses import dataclass
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.db.models import ChatMapping, IncomingEvent, MessageLink
from app.db.session import session_scope

TELEGRAM_SOURCE = "telegram"


@dataclass(frozen=True)
class TelegramAttachment:
    file_id: str
    filename: str


@dataclass(frozen=True)
class TelegramTopicMessage:
    telegram_chat_id: str
    telegram_topic_id: int
    telegram_message_id: int
    sender_user_id: str | None
    text: str
    attachments: tuple[TelegramAttachment, ...] = ()
    has_multiple_attachments: bool = False
    media_group_id: str | None = None


class BitrixMessageSender(Protocol):
    async def im_message_add(self, *, dialog_id: str, message: str) -> str: ...

    async def im_file_upload(
        self,
        *,
        dialog_id: str,
        filename: str,
        content_base64: str,
        message: str | None = None,
    ) -> str: ...

    async def im_message_update(self, *, message_id: str, message: str) -> None: ...

    async def im_message_delete(self, *, message_id: str) -> None: ...


class TelegramFileDownloader(Protocol):
    async def download_file(self, *, file_id: str) -> bytes: ...

    async def send_message(
        self,
        *,
        chat_id: str,
        text: str,
        message_thread_id: int | None = None,
    ) -> int: ...


class TelegramToBitrixStore(Protocol):
    async def get_mapping_by_telegram_topic(
        self,
        *,
        telegram_chat_id: str,
        telegram_topic_id: int,
    ) -> ChatMapping | None: ...

    async def get_message_link_by_telegram_message(
        self,
        *,
        telegram_chat_id: str,
        telegram_message_id: int,
    ) -> MessageLink | None: ...

    async def create_telegram_to_bitrix_link(
        self,
        *,
        mapping: ChatMapping,
        telegram_message_id: int,
        bitrix_message_id: str,
        source_user_id: str | None,
    ) -> None: ...

    async def mark_telegram_to_bitrix_link_deleted(
        self,
        *,
        telegram_chat_id: str,
        telegram_message_id: int,
    ) -> None: ...


class TelegramEventStore:
    async def record_telegram_update(self, update: dict[str, Any]) -> None:
        event_key = self._event_key(update)
        async with session_scope() as session:
            statement = (
                insert(IncomingEvent)
                .values(
                    source=TELEGRAM_SOURCE,
                    event_key=event_key,
                    payload=update,
                    status="received",
                )
                .on_conflict_do_nothing(
                    constraint="uq_incoming_events_source_key",
                )
            )
            await session.execute(statement)

    async def get_mapping_by_telegram_topic(
        self,
        *,
        telegram_chat_id: str,
        telegram_topic_id: int,
    ) -> ChatMapping | None:
        async with session_scope() as session:
            result = await session.execute(
                select(ChatMapping).where(
                    ChatMapping.telegram_chat_id == telegram_chat_id,
                    ChatMapping.telegram_topic_id == telegram_topic_id,
                )
            )
            return result.scalar_one_or_none()

    async def get_message_link_by_telegram_message(
        self,
        *,
        telegram_chat_id: str,
        telegram_message_id: int,
    ) -> MessageLink | None:
        async with session_scope() as session:
            result = await session.execute(
                select(MessageLink).where(
                    MessageLink.telegram_chat_id == telegram_chat_id,
                    MessageLink.telegram_message_id == telegram_message_id,
                )
            )
            return result.scalar_one_or_none()

    async def create_telegram_to_bitrix_link(
        self,
        *,
        mapping: ChatMapping,
        telegram_message_id: int,
        bitrix_message_id: str,
        source_user_id: str | None,
    ) -> None:
        async with session_scope() as session:
            statement = (
                insert(MessageLink)
                .values(
                    direction="telegram_to_bitrix",
                    bitrix_chat_id=mapping.bitrix_chat_id,
                    bitrix_message_id=bitrix_message_id,
                    telegram_chat_id=mapping.telegram_chat_id,
                    telegram_topic_id=mapping.telegram_topic_id,
                    telegram_message_id=telegram_message_id,
                    source_user_id=source_user_id,
                )
                .on_conflict_do_nothing(constraint="uq_message_links_telegram_message")
            )
            await session.execute(statement)

    async def mark_telegram_to_bitrix_link_deleted(
        self,
        *,
        telegram_chat_id: str,
        telegram_message_id: int,
    ) -> None:
        async with session_scope() as session:
            result = await session.execute(
                select(MessageLink).where(
                    MessageLink.direction == "telegram_to_bitrix",
                    MessageLink.telegram_chat_id == telegram_chat_id,
                    MessageLink.telegram_message_id == telegram_message_id,
                )
            )
            link = result.scalar_one_or_none()
            if link is not None:
                link.direction = "telegram_to_bitrix_deleted"

    @staticmethod
    def _event_key(update: dict[str, Any]) -> str:
        update_id = update.get("update_id")
        if update_id is not None:
            return f"update:{update_id}"

        payload = json.dumps(update, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        payload_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        return f"payload:{payload_hash}"


class TelegramToBitrixProcessor:
    def __init__(
        self,
        *,
        bitrix_client: BitrixMessageSender,
        store: TelegramToBitrixStore,
        telegram_client: TelegramFileDownloader | None = None,
    ) -> None:
        self._bitrix_client = bitrix_client
        self._store = store
        self._telegram_client = telegram_client
        self._notified_media_groups: set[str] = set()

    async def process_update(self, update: dict[str, Any]) -> None:
        edited_message = parse_telegram_topic_message(update, payload_key="edited_message")
        if edited_message is not None:
            await self._process_edited_message(edited_message)
            return

        message = parse_telegram_topic_message(update)
        if message is None:
            return

        existing_link = await self._store.get_message_link_by_telegram_message(
            telegram_chat_id=message.telegram_chat_id,
            telegram_message_id=message.telegram_message_id,
        )
        if existing_link is not None:
            return

        mapping = await self._store.get_mapping_by_telegram_topic(
            telegram_chat_id=message.telegram_chat_id,
            telegram_topic_id=message.telegram_topic_id,
        )
        if mapping is None or not mapping.bitrix_dialog_id:
            return

        if message.has_multiple_attachments:
            await self._notify_multiple_attachments(message)
            return

        if message.attachments:
            if self._telegram_client is None:
                return
            attachment = message.attachments[0]
            file_content = await self._telegram_client.download_file(file_id=attachment.file_id)
            bitrix_message_id = await self._bitrix_client.im_file_upload(
                dialog_id=mapping.bitrix_dialog_id,
                filename=attachment.filename,
                content_base64=base64.b64encode(file_content).decode("ascii"),
                message=message.text or None,
            )
        else:
            bitrix_message_id = await self._bitrix_client.im_message_add(
                dialog_id=mapping.bitrix_dialog_id,
                message=message.text,
            )
        await self._store.create_telegram_to_bitrix_link(
            mapping=mapping,
            telegram_message_id=message.telegram_message_id,
            bitrix_message_id=bitrix_message_id,
            source_user_id=message.sender_user_id,
        )

    async def _notify_multiple_attachments(self, message: TelegramTopicMessage) -> None:
        if self._telegram_client is None:
            return
        if message.media_group_id is not None:
            media_group_key = f"{message.telegram_chat_id}:{message.media_group_id}"
            if media_group_key in self._notified_media_groups:
                return
            self._notified_media_groups.add(media_group_key)

        await self._telegram_client.send_message(
            chat_id=message.telegram_chat_id,
            message_thread_id=message.telegram_topic_id,
            text=(
                "⚠️ Несколько вложений одним сообщением не пересылаю в Bitrix. "
                "Пришли, пожалуйста, один файл или документ за раз."
            ),
        )

    async def _process_edited_message(self, message: TelegramTopicMessage) -> None:
        existing_link = await self._store.get_message_link_by_telegram_message(
            telegram_chat_id=message.telegram_chat_id,
            telegram_message_id=message.telegram_message_id,
        )
        if existing_link is None or not existing_link.bitrix_message_id:
            return
        if getattr(existing_link, "direction", None) == "telegram_to_bitrix_deleted":
            return

        if _has_delete_marker(message.text):
            await self._bitrix_client.im_message_delete(message_id=existing_link.bitrix_message_id)
            await self._store.mark_telegram_to_bitrix_link_deleted(
                telegram_chat_id=message.telegram_chat_id,
                telegram_message_id=message.telegram_message_id,
            )
            return

        await self._bitrix_client.im_message_update(
            message_id=existing_link.bitrix_message_id,
            message=message.text,
        )


def _has_delete_marker(text: str) -> bool:
    return "[del]" in text.lower()


def _telegram_attachments(raw_message: dict[str, Any]) -> tuple[TelegramAttachment, ...]:
    attachments: list[TelegramAttachment] = []

    document = raw_message.get("document")
    if isinstance(document, dict):
        attachment = _attachment_from_file_object(document, default_filename="document")
        if attachment is not None:
            attachments.append(attachment)

    photo_sizes = raw_message.get("photo")
    if isinstance(photo_sizes, list) and photo_sizes:
        largest_photo = max(
            (photo for photo in photo_sizes if isinstance(photo, dict)),
            key=lambda photo: int(photo.get("file_size") or 0),
            default=None,
        )
        if largest_photo is not None:
            attachment = _attachment_from_file_object(largest_photo, default_filename="photo.jpg")
            if attachment is not None:
                attachments.append(attachment)

    for key, default_filename in (
        ("animation", "animation.mp4"),
        ("audio", "audio"),
        ("video", "video.mp4"),
        ("voice", "voice.ogg"),
        ("video_note", "video_note.mp4"),
    ):
        file_object = raw_message.get(key)
        if isinstance(file_object, dict):
            attachment = _attachment_from_file_object(
                file_object,
                default_filename=default_filename,
            )
            if attachment is not None:
                attachments.append(attachment)

    return tuple(attachments)


def _attachment_from_file_object(
    file_object: dict[str, Any],
    *,
    default_filename: str,
) -> TelegramAttachment | None:
    file_id = file_object.get("file_id")
    if not isinstance(file_id, str) or not file_id:
        return None
    filename = file_object.get("file_name")
    if not isinstance(filename, str) or not filename.strip():
        filename = default_filename
    return TelegramAttachment(file_id=file_id, filename=filename.strip())


def parse_telegram_topic_message(
    update: dict[str, Any],
    *,
    payload_key: str = "message",
) -> TelegramTopicMessage | None:
    raw_message = update.get(payload_key)
    if not isinstance(raw_message, dict):
        return None

    sender = raw_message.get("from")
    if isinstance(sender, dict) and sender.get("is_bot") is True:
        return None

    text = raw_message.get("text") or raw_message.get("caption") or ""
    if not isinstance(text, str):
        text = ""
    text = text.strip()
    attachments = _telegram_attachments(raw_message)
    media_group_id = raw_message.get("media_group_id")
    if not isinstance(media_group_id, str):
        media_group_id = None
    has_multiple_attachments = media_group_id is not None or len(attachments) > 1
    if not text and not attachments and not has_multiple_attachments:
        return None

    chat = raw_message.get("chat")
    if not isinstance(chat, dict):
        return None

    chat_id = chat.get("id")
    topic_id = raw_message.get("message_thread_id")
    message_id = raw_message.get("message_id")
    if chat_id is None or topic_id is None or message_id is None:
        return None

    sender_user_id = None
    if isinstance(sender, dict) and sender.get("id") is not None:
        sender_user_id = str(sender["id"])

    return TelegramTopicMessage(
        telegram_chat_id=str(chat_id),
        telegram_topic_id=int(topic_id),
        telegram_message_id=int(message_id),
        sender_user_id=sender_user_id,
        text=text,
        attachments=attachments,
        has_multiple_attachments=has_multiple_attachments,
        media_group_id=media_group_id,
    )
