import mimetypes
from dataclasses import dataclass
from typing import Protocol

import aiohttp
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from app.bitrix.client import BitrixClientError
from app.db.models import ChatMapping, IncomingEvent, MessageLink
from app.db.session import session_scope
from app.sync.bitrix_events import BITRIX_SOURCE
from app.sync.bitrix_messages import (
    BitrixAttachment,
    BitrixMessageEvent,
    bitrix_user_display_name,
    format_bitrix_message_for_telegram,
    topic_title_for_bitrix_message,
)
from app.telegram.client import (
    TelegramClientError,
    is_message_not_modified_error,
    is_no_text_to_edit_error,
)


class BitrixUserClient(Protocol):
    async def user_get(self, user_id: str) -> dict | None: ...

    async def im_file_download(self, *, dialog_id: str, file_id: str) -> str | None: ...

    async def disk_file_get(self, *, file_id: str) -> dict | None: ...


class TelegramMessageClient(Protocol):
    async def create_forum_topic(self, *, chat_id: str, name: str) -> int: ...

    async def edit_forum_topic(
        self,
        *,
        chat_id: str,
        message_thread_id: int,
        name: str,
    ) -> None: ...

    async def unpin_all_forum_topic_messages(
        self,
        *,
        chat_id: str,
        message_thread_id: int,
    ) -> None: ...

    async def send_message(
        self,
        *,
        chat_id: str,
        text: str,
        message_thread_id: int | None = None,
    ) -> int: ...

    async def send_photo(
        self,
        *,
        chat_id: str,
        photo: str,
        caption: str | None = None,
        message_thread_id: int | None = None,
    ) -> int: ...

    async def send_photo_file(
        self,
        *,
        chat_id: str,
        photo: bytes,
        filename: str,
        caption: str | None = None,
        message_thread_id: int | None = None,
    ) -> int: ...

    async def send_document(
        self,
        *,
        chat_id: str,
        document: str,
        caption: str | None = None,
        message_thread_id: int | None = None,
    ) -> int: ...

    async def send_document_file(
        self,
        *,
        chat_id: str,
        document: bytes,
        filename: str,
        caption: str | None = None,
        message_thread_id: int | None = None,
    ) -> int: ...

    async def edit_message_text(
        self,
        *,
        chat_id: str,
        message_id: int,
        text: str,
        parse_mode: str | None = None,
    ) -> None: ...

    async def edit_message_caption(
        self,
        *,
        chat_id: str,
        message_id: int,
        caption: str,
        parse_mode: str | None = None,
    ) -> None: ...


class BitrixMessageStore:
    async def get_chat_mapping(self, bitrix_chat_id: str) -> ChatMapping | None:
        async with session_scope() as session:
            result = await session.execute(
                select(ChatMapping).where(ChatMapping.bitrix_chat_id == bitrix_chat_id)
            )
            return result.scalar_one_or_none()

    async def create_chat_mapping(
        self,
        *,
        bitrix_chat_id: str,
        bitrix_dialog_id: str,
        telegram_chat_id: str,
        telegram_topic_id: int,
        display_name: str,
    ) -> None:
        async with session_scope() as session:
            statement = (
                insert(ChatMapping)
                .values(
                    bitrix_chat_id=bitrix_chat_id,
                    bitrix_dialog_id=bitrix_dialog_id,
                    telegram_chat_id=telegram_chat_id,
                    telegram_topic_id=telegram_topic_id,
                    display_name=display_name,
                )
                .on_conflict_do_nothing(constraint="uq_chat_mappings_bitrix_chat_id")
            )
            await session.execute(statement)

    async def update_chat_mapping_display_name(
        self,
        *,
        bitrix_chat_id: str,
        display_name: str,
    ) -> None:
        async with session_scope() as session:
            await session.execute(
                update(ChatMapping)
                .where(ChatMapping.bitrix_chat_id == bitrix_chat_id)
                .values(display_name=display_name)
            )

    async def get_message_link(
        self,
        *,
        bitrix_chat_id: str,
        bitrix_message_id: str,
    ) -> MessageLink | None:
        async with session_scope() as session:
            result = await session.execute(
                select(MessageLink).where(
                    MessageLink.bitrix_chat_id == bitrix_chat_id,
                    MessageLink.bitrix_message_id == bitrix_message_id,
                )
            )
            return result.scalar_one_or_none()

    async def create_message_link(
        self,
        *,
        message: BitrixMessageEvent,
        telegram_chat_id: str,
        telegram_topic_id: int,
        telegram_message_id: int,
    ) -> None:
        async with session_scope() as session:
            statement = (
                insert(MessageLink)
                .values(
                    direction="bitrix_to_telegram",
                    bitrix_chat_id=message.chat_id,
                    bitrix_message_id=message.message_id,
                    telegram_chat_id=telegram_chat_id,
                    telegram_topic_id=telegram_topic_id,
                    telegram_message_id=telegram_message_id,
                    source_user_id=message.author_id or None,
                )
                .on_conflict_do_nothing(constraint="uq_message_links_bitrix_message")
            )
            await session.execute(statement)

    async def find_original_text(
        self,
        *,
        bitrix_chat_id: str,
        bitrix_message_id: str,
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
                parsed = _parse_payload_message_id(payload)
                if parsed == (bitrix_chat_id, bitrix_message_id):
                    message = payload.get("data", {}).get("message", {})
                    if isinstance(message, dict):
                        text = message.get("text") or message.get("message")
                        if text is not None:
                            return str(text)
            return None


@dataclass(frozen=True)
class ResolvedBitrixAttachments:
    attachments: tuple[BitrixAttachment, ...]
    missing_count: int = 0


class BitrixMessageForwarder:
    def __init__(
        self,
        *,
        bitrix_client: BitrixUserClient,
        telegram_client: TelegramMessageClient,
        store: BitrixMessageStore,
        telegram_chat_id: str,
        self_user_id: str,
    ) -> None:
        self._bitrix_client = bitrix_client
        self._telegram_client = telegram_client
        self._store = store
        self._telegram_chat_id = telegram_chat_id
        self._self_user_id = self_user_id

    async def ensure_mapping(self, message: BitrixMessageEvent) -> ChatMapping:
        peer_name = await self._private_peer_name(message) if message.is_private else None
        topic_title = topic_title_for_bitrix_message(message, peer_name=peer_name)
        mapping = await self._store.get_chat_mapping(message.chat_id)
        if mapping is not None:
            if mapping.display_name != topic_title:
                await self._telegram_client.edit_forum_topic(
                    chat_id=mapping.telegram_chat_id,
                    message_thread_id=mapping.telegram_topic_id,
                    name=topic_title,
                )
                await self._clear_topic_pins(
                    chat_id=mapping.telegram_chat_id,
                    message_thread_id=mapping.telegram_topic_id,
                )
                await self._store.update_chat_mapping_display_name(
                    bitrix_chat_id=message.chat_id,
                    display_name=topic_title,
                )
                mapping = await self._store.get_chat_mapping(message.chat_id)
                if mapping is None:
                    raise RuntimeError("Chat mapping was not persisted")
            return mapping

        topic_id = await self._telegram_client.create_forum_topic(
            chat_id=self._telegram_chat_id,
            name=topic_title,
        )
        await self._clear_topic_pins(chat_id=self._telegram_chat_id, message_thread_id=topic_id)
        await self._store.create_chat_mapping(
            bitrix_chat_id=message.chat_id,
            bitrix_dialog_id=message.dialog_id,
            telegram_chat_id=self._telegram_chat_id,
            telegram_topic_id=topic_id,
            display_name=topic_title,
        )
        mapping = await self._store.get_chat_mapping(message.chat_id)
        if mapping is None:
            raise RuntimeError("Chat mapping was not persisted")
        return mapping

    async def forward_new_message(self, message: BitrixMessageEvent) -> None:
        existing_link = await self._store.get_message_link(
            bitrix_chat_id=message.chat_id,
            bitrix_message_id=message.message_id,
        )
        if existing_link is not None:
            return

        mapping = await self.ensure_mapping(message)
        formatted_text = format_bitrix_message_for_telegram(
            message,
            self_user_id=self._self_user_id,
        )
        telegram_message_id = await self._send_new_message(
            message,
            chat_id=mapping.telegram_chat_id,
            message_thread_id=mapping.telegram_topic_id,
            text=formatted_text,
        )
        await self._store.create_message_link(
            message=message,
            telegram_chat_id=mapping.telegram_chat_id,
            telegram_topic_id=mapping.telegram_topic_id,
            telegram_message_id=telegram_message_id,
        )

    async def _send_new_message(
        self,
        message: BitrixMessageEvent,
        *,
        chat_id: str,
        message_thread_id: int,
        text: str,
    ) -> int:
        resolved_attachments = await self._attachments_with_download_urls(message)
        attachments = resolved_attachments.attachments
        if resolved_attachments.missing_count:
            text = _text_with_deleted_attachment_marker(text, resolved_attachments.missing_count)
        if not attachments:
            return await self._telegram_client.send_message(
                chat_id=chat_id,
                message_thread_id=message_thread_id,
                text=text,
            )

        if len(attachments) == 1:
            attachment = attachments[0]
            caption = _truncate_caption(text)
            if attachment.is_image:
                return await self._send_photo_attachment(
                    chat_id=chat_id,
                    message_thread_id=message_thread_id,
                    attachment=attachment,
                    caption=caption,
                )
            return await self._send_document_attachment(
                chat_id=chat_id,
                message_thread_id=message_thread_id,
                attachment=attachment,
                caption=caption,
            )

        first_image = _first_image(attachments)
        if first_image is not None:
            suffix = _remaining_attachments_suffix(len(attachments) - 1)
            return await self._send_photo_attachment(
                chat_id=chat_id,
                message_thread_id=message_thread_id,
                attachment=first_image,
                caption=_truncate_caption(text, suffix=suffix),
            )

        return await self._telegram_client.send_message(
            chat_id=chat_id,
            message_thread_id=message_thread_id,
            text=_text_with_suffix(text, _attachments_suffix(len(attachments))),
        )

    async def _send_photo_attachment(
        self,
        *,
        chat_id: str,
        message_thread_id: int,
        attachment: BitrixAttachment,
        caption: str,
    ) -> int:
        try:
            return await self._telegram_client.send_photo(
                chat_id=chat_id,
                message_thread_id=message_thread_id,
                photo=attachment.download_url,
                caption=caption,
            )
        except TelegramClientError as error:
            if not _is_telegram_url_fetch_error(error):
                raise
        content = await _download_url_content(attachment.download_url)
        if content is None:
            raise TelegramClientError("Telegram could not fetch URL and local download failed")
        return await self._telegram_client.send_photo_file(
            chat_id=chat_id,
            message_thread_id=message_thread_id,
            photo=content,
            filename=_attachment_filename(attachment, default="image"),
            caption=caption,
        )

    async def _send_document_attachment(
        self,
        *,
        chat_id: str,
        message_thread_id: int,
        attachment: BitrixAttachment,
        caption: str,
    ) -> int:
        content = await _download_url_content(attachment.download_url)
        if content is not None:
            return await self._telegram_client.send_document_file(
                chat_id=chat_id,
                message_thread_id=message_thread_id,
                document=content,
                filename=_attachment_filename(attachment, default="file"),
                caption=caption,
            )
        try:
            return await self._telegram_client.send_document(
                chat_id=chat_id,
                message_thread_id=message_thread_id,
                document=attachment.download_url,
                caption=caption,
            )
        except TelegramClientError as error:
            if not _is_telegram_url_fetch_error(error):
                raise
        raise TelegramClientError("Telegram could not fetch URL and local download failed")

    async def _attachments_with_download_urls(
        self,
        message: BitrixMessageEvent,
    ) -> ResolvedBitrixAttachments:
        attachments: list[BitrixAttachment] = []
        missing_count = 0
        for attachment in message.attachments:
            metadata = await self._attachment_metadata(attachment)
            attachment_name = metadata.get("name") or attachment.name
            attachment_mime_type = metadata.get("mime_type") or attachment.mime_type
            if attachment.download_url:
                attachments.append(
                    BitrixAttachment(
                        file_id=attachment.file_id,
                        name=attachment_name,
                        mime_type=attachment_mime_type,
                        download_url=attachment.download_url,
                        is_image=attachment.is_image
                        or _attachment_name_or_mime_is_image(attachment_name, attachment_mime_type),
                    )
                )
                continue
            if not attachment.file_id:
                continue
            try:
                download_url = await self._bitrix_client.im_file_download(
                    dialog_id=message.dialog_id,
                    file_id=attachment.file_id,
                )
            except BitrixClientError as error:
                if _is_bitrix_file_not_found_error(error):
                    missing_count += 1
                    continue
                raise
            if not download_url:
                continue
            is_image = attachment.is_image
            mime_type = attachment_mime_type
            if not is_image and not attachment_name and not mime_type:
                mime_type = await _download_url_content_type(download_url)
                is_image = mime_type.startswith("image/")
            else:
                is_image = is_image or _attachment_name_or_mime_is_image(attachment_name, mime_type)
            attachments.append(
                BitrixAttachment(
                    file_id=attachment.file_id,
                    name=attachment_name,
                    mime_type=mime_type,
                    download_url=download_url,
                    is_image=is_image,
                )
            )
        return ResolvedBitrixAttachments(tuple(attachments), missing_count)

    async def _attachment_metadata(self, attachment: BitrixAttachment) -> dict[str, str]:
        if not attachment.file_id or (attachment.name and attachment.mime_type):
            return {}
        try:
            raw = await self._bitrix_client.disk_file_get(file_id=attachment.file_id)
        except Exception:
            return {}
        if not raw:
            return {}
        name = str(raw.get("NAME") or raw.get("name") or "").strip()
        mime_type = str(raw.get("CONTENT_TYPE") or raw.get("contentType") or "").strip()
        return {"name": name, "mime_type": mime_type}

    async def edit_existing_message(
        self,
        message: BitrixMessageEvent,
        *,
        text: str,
        parse_mode: str | None = None,
    ) -> None:
        await self._refresh_existing_mapping_title(message)
        link = await self._store.get_message_link(
            bitrix_chat_id=message.chat_id,
            bitrix_message_id=message.message_id,
        )
        if (
            link is None
            or link.direction.startswith("telegram_to_bitrix")
            or link.telegram_chat_id is None
            or link.telegram_message_id is None
        ):
            return
        try:
            await self._telegram_client.edit_message_text(
                chat_id=link.telegram_chat_id,
                message_id=link.telegram_message_id,
                text=text,
                parse_mode=parse_mode,
            )
        except TelegramClientError as error:
            if is_message_not_modified_error(error):
                return
            if is_no_text_to_edit_error(error):
                caption = _media_update_empty_caption_marker(
                    message,
                    self_user_id=self._self_user_id,
                ) if message.attachments and not message.text.strip() else text
                try:
                    await self._telegram_client.edit_message_caption(
                        chat_id=link.telegram_chat_id,
                        message_id=link.telegram_message_id,
                        caption=caption,
                        parse_mode=parse_mode,
                    )
                except TelegramClientError as caption_error:
                    if is_message_not_modified_error(caption_error):
                        return
                    raise
                return
            raise

    async def _refresh_existing_mapping_title(self, message: BitrixMessageEvent) -> None:
        mapping = await self._store.get_chat_mapping(message.chat_id)
        if mapping is None:
            return

        peer_name = await self._private_peer_name(message) if message.is_private else None
        topic_title = topic_title_for_bitrix_message(message, peer_name=peer_name)
        if mapping.display_name == topic_title:
            return

        await self._telegram_client.edit_forum_topic(
            chat_id=mapping.telegram_chat_id,
            message_thread_id=mapping.telegram_topic_id,
            name=topic_title,
        )
        await self._clear_topic_pins(
            chat_id=mapping.telegram_chat_id,
            message_thread_id=mapping.telegram_topic_id,
        )
        await self._store.update_chat_mapping_display_name(
            bitrix_chat_id=message.chat_id,
            display_name=topic_title,
        )

    async def _clear_topic_pins(self, *, chat_id: str, message_thread_id: int) -> None:
        try:
            await self._telegram_client.unpin_all_forum_topic_messages(
                chat_id=chat_id,
                message_thread_id=message_thread_id,
            )
        except TelegramClientError:
            return

    async def _private_peer_name(self, message: BitrixMessageEvent) -> str | None:
        if not message.dialog_id or message.dialog_id == self._self_user_id:
            return None
        user = await self._bitrix_client.user_get(message.dialog_id)
        if not user:
            return None
        return bitrix_user_display_name(user, message.dialog_id)


def _parse_payload_message_id(payload: dict) -> tuple[str, str] | None:
    data = payload.get("data")
    if not isinstance(data, dict):
        return None
    message = data.get("message")
    chat = data.get("chat")
    if not isinstance(message, dict):
        return None
    if not isinstance(chat, dict):
        chat = {}
    chat_id = message.get("chatId") or message.get("chat_id") or chat.get("id")
    message_id = message.get("id") or message.get("ID")
    if chat_id is None or message_id is None:
        return None
    return str(chat_id), str(message_id)


TELEGRAM_CAPTION_LIMIT = 1024


async def _download_url_is_image(download_url: str) -> bool:
    content_type = await _download_url_content_type(download_url)
    return content_type.startswith("image/")


def _attachment_name_or_mime_is_image(name: str, mime_type: str) -> bool:
    return mime_type.lower().startswith("image/") or name.lower().endswith(
        (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".heic")
    )


def _media_update_empty_caption_marker(
    message: BitrixMessageEvent,
    *,
    self_user_id: str,
) -> str:
    formatted = format_bitrix_message_for_telegram(message, self_user_id=self_user_id).strip()
    if formatted.startswith("↗️"):
        return formatted.rstrip(": ")
    return ""


async def _download_url_content_type(download_url: str) -> str:
    try:
        async with aiohttp.ClientSession() as session:
            async with session.head(download_url, allow_redirects=True) as response:
                content_type = response.headers.get("content-type") or ""
                if content_type:
                    return content_type.split(";", 1)[0].strip().lower()
    except aiohttp.ClientError:
        return ""
    return ""


async def _download_url_content(download_url: str) -> bytes | None:
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(download_url, allow_redirects=True) as response:
                if response.status >= 400:
                    return None
                return await response.read()
    except aiohttp.ClientError:
        return None


def _is_telegram_url_fetch_error(error: BaseException) -> bool:
    return "failed to get http url content" in str(error).lower()


def _is_bitrix_file_not_found_error(error: BaseException) -> bool:
    return "FILE_NOT_FOUND" in str(error)


def _attachment_filename(attachment: BitrixAttachment, *, default: str) -> str:
    if attachment.name:
        return attachment.name
    extension = _extension_for_attachment(attachment)
    stem = attachment.file_id or default
    return f"{stem}{extension}"


def _extension_for_attachment(attachment: BitrixAttachment) -> str:
    mime_type = (attachment.mime_type or "").split(";", 1)[0].strip().lower()
    if mime_type == "text/plain":
        return ".txt"
    if mime_type:
        extension = mimetypes.guess_extension(mime_type)
        if extension:
            return extension
    if attachment.is_image:
        return ".jpg"
    return ""


def _first_image(attachments: tuple[BitrixAttachment, ...]) -> BitrixAttachment | None:
    for attachment in attachments:
        if attachment.is_image:
            return attachment
    return None


def _truncate_caption(text: str, *, suffix: str = "") -> str:
    suffix_text = f"\n\n{suffix}" if suffix else ""
    available = TELEGRAM_CAPTION_LIMIT - len(suffix_text)
    if available <= 3:
        return suffix_text[-TELEGRAM_CAPTION_LIMIT:]
    if len(text) <= available:
        return f"{text}{suffix_text}"
    return f"{text[: available - 3]}...{suffix_text}"


def _text_with_suffix(text: str, suffix: str) -> str:
    if not text:
        return suffix
    return f"{text}\n\n{suffix}"


def _text_with_deleted_attachment_marker(text: str, count: int) -> str:
    marker = _deleted_attachments_suffix(count)
    stripped = text.rstrip()
    if stripped.endswith(":"):
        return f"{stripped} {marker}"
    return _text_with_suffix(text, marker)


def _deleted_attachments_suffix(count: int) -> str:
    if count == 1:
        return "📎 <Вложение удалено>"
    return f"📎 {count} удалённых {_attachment_word(count)}"


def _remaining_attachments_suffix(count: int) -> str:
    return f"📎 ещё {count} {_attachment_word(count)}"


def _attachments_suffix(count: int) -> str:
    return f"📎 {count} {_attachment_word(count)}"


def _attachment_word(count: int) -> str:
    if count % 10 == 1 and count % 100 != 11:
        return "вложение"
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return "вложения"
    return "вложений"
