import re
from dataclasses import dataclass, field
from html import escape, unescape
from pathlib import PurePosixPath
from typing import Any

BITRIX_MESSAGE_ADD = "ONIMV2MESSAGEADD"
BITRIX_MESSAGE_UPDATE = "ONIMV2MESSAGEUPDATE"
BITRIX_MESSAGE_DELETE = "ONIMV2MESSAGEDELETE"
BITRIX_MESSAGE_EVENTS = {BITRIX_MESSAGE_ADD, BITRIX_MESSAGE_UPDATE, BITRIX_MESSAGE_DELETE}
BITRIX_URL_TAG_RE = re.compile(r"\[url\](.*?)\[/url\]", re.IGNORECASE | re.DOTALL)
BITRIX_LABELED_URL_TAG_RE = re.compile(
    r"\[url=(.*?)\](.*?)\[/url\]",
    re.IGNORECASE | re.DOTALL,
)


@dataclass(frozen=True)
class BitrixAttachment:
    file_id: str
    name: str
    mime_type: str
    download_url: str
    is_image: bool


@dataclass(frozen=True)
class BitrixMessageEvent:
    event_id: str
    event_type: str
    message_id: str
    chat_id: str
    dialog_id: str
    chat_name: str
    chat_type: str
    message_type: str
    author_id: str
    author_name: str
    text: str
    is_private: bool
    attachments: tuple[BitrixAttachment, ...] = field(default_factory=tuple)

    @property
    def is_add(self) -> bool:
        return self.event_type == BITRIX_MESSAGE_ADD

    @property
    def is_update(self) -> bool:
        return self.event_type == BITRIX_MESSAGE_UPDATE

    @property
    def is_delete(self) -> bool:
        return self.event_type == BITRIX_MESSAGE_DELETE


def parse_bitrix_message_event(event: dict[str, Any]) -> BitrixMessageEvent | None:
    event_type = _string_value(event.get("type"))
    if event_type not in BITRIX_MESSAGE_EVENTS:
        return None

    data = event.get("data")
    if not isinstance(data, dict):
        return None

    chat = data.get("chat") or data.get("dialog") or {}
    message = data.get("message") or data.get("MESSAGE") or {}
    user = data.get("user") or data.get("author") or {}
    if not isinstance(chat, dict):
        chat = {}
    if not isinstance(message, dict):
        message = {}
    if not isinstance(user, dict):
        user = {}

    event_id = _string_value(event.get("eventId"))
    message_id = _message_id(data, message)
    chat_id = _chat_id(data, chat, message)
    dialog_id = _string_value(
        chat.get("dialogId")
        or chat.get("dialog_id")
        or data.get("dialogId")
        or data.get("dialog_id")
        or chat_id
    )
    author_id = _string_value(
        message.get("authorId")
        or message.get("author_id")
        or data.get("authorId")
        or data.get("author_id")
        or user.get("id")
        or user.get("ID")
    )
    text = _message_text(data, message)
    attachments = _message_attachments(data, message)

    if not event_id or not message_id or not chat_id:
        return None
    if event_type != BITRIX_MESSAGE_DELETE and (not author_id or (not text and not attachments)):
        return None

    chat_type = _string_value(chat.get("type"))
    message_type = _string_value(chat.get("messageType") or chat.get("message_type"))
    is_private = chat_type == "private" or message_type == "P" or not dialog_id.startswith("chat")

    return BitrixMessageEvent(
        event_id=event_id,
        event_type=event_type,
        message_id=message_id,
        chat_id=chat_id,
        dialog_id=dialog_id,
        chat_name=_string_value(chat.get("name")),
        chat_type=chat_type,
        message_type=message_type,
        author_id=author_id,
        author_name=_author_name(user, author_id),
        text=text,
        is_private=is_private,
        attachments=attachments,
    )


def topic_title_for_bitrix_message(
    message: BitrixMessageEvent,
    *,
    peer_name: str | None = None,
) -> str:
    if message.is_private:
        title_subject = _clean_optional(peer_name) or message.dialog_id or message.chat_id
    else:
        title_subject = _clean_optional(message.chat_name) or message.dialog_id or message.chat_id
    return title_subject[:128]


def format_bitrix_message_for_telegram(
    message: BitrixMessageEvent,
    *,
    self_user_id: str | None = None,
) -> str:
    is_self = self_user_id is not None and message.author_id == str(self_user_id)
    if is_self:
        return f"↗️ {message.author_name}: {message.text}"
    return f"{message.author_name}: {message.text}"


def format_deleted_bitrix_message_for_telegram(original_text: str) -> str:
    text = _normalize_text(original_text) or "Сообщение удалено"
    return f"<s>{escape(text)}</s>\n\n<i>deleted</i>"


def bitrix_user_display_name(user: dict[str, Any], fallback_id: str) -> str:
    return _author_name(user, fallback_id)


def _message_id(data: dict[str, Any], message: dict[str, Any]) -> str:
    return _string_value(
        message.get("id")
        or message.get("ID")
        or data.get("messageId")
        or data.get("message_id")
        or data.get("MESSAGE_ID")
    )


def _chat_id(data: dict[str, Any], chat: dict[str, Any], message: dict[str, Any]) -> str:
    return _string_value(
        message.get("chatId")
        or message.get("chat_id")
        or chat.get("id")
        or chat.get("ID")
        or data.get("chatId")
        or data.get("chat_id")
        or data.get("CHAT_ID")
    )


def _message_text(data: dict[str, Any], message: dict[str, Any]) -> str:
    for source in (message, data):
        for key in ("text", "message", "MESSAGE", "TEXT"):
            value = source.get(key)
            if value is not None and not isinstance(value, dict | list):
                return _normalize_text(str(value))
    return ""


def _message_attachments(
    data: dict[str, Any],
    message: dict[str, Any],
) -> tuple[BitrixAttachment, ...]:
    attachments: list[BitrixAttachment] = []
    for source in (message, data):
        for key in (
            "files",
            "FILES",
            "file",
            "FILE",
            "attachments",
            "ATTACHMENTS",
            "attach",
            "ATTACH",
        ):
            attachments.extend(_attachments_from_value(source.get(key)))
        params = source.get("params") or source.get("PARAMS")
        if isinstance(params, dict):
            attachments.extend(_attachments_from_params(params))
    return tuple(_deduplicate_attachments(attachments))


def _attachments_from_params(params: dict[str, Any]) -> list[BitrixAttachment]:
    file_ids = params.get("FILE_ID") or params.get("fileId") or params.get("file_id")
    if file_ids is None:
        return []
    if not isinstance(file_ids, list | tuple):
        file_ids = [file_ids]

    attachments: list[BitrixAttachment] = []
    for file_id in file_ids:
        normalized_file_id = _string_value(file_id)
        if not normalized_file_id:
            continue
        attachments.append(
            BitrixAttachment(
                file_id=normalized_file_id,
                name="",
                mime_type="",
                download_url="",
                is_image=False,
            )
        )
    return attachments


def _attachments_from_value(value: Any) -> list[BitrixAttachment]:
    if value is None:
        return []
    if isinstance(value, list | tuple):
        attachments: list[BitrixAttachment] = []
        for item in value:
            attachments.extend(_attachments_from_value(item))
        return attachments
    if isinstance(value, dict):
        attachment = _attachment_from_dict(value)
        if attachment is not None:
            return [attachment]
        attachments = []
        for item in value.values():
            attachments.extend(_attachments_from_value(item))
        return attachments
    return []


def _attachment_from_dict(raw: dict[str, Any]) -> BitrixAttachment | None:
    file_id = _string_value(
        raw.get("id")
        or raw.get("ID")
        or raw.get("fileId")
        or raw.get("file_id")
        or raw.get("FILE_ID")
        or raw.get("diskFileId")
        or raw.get("DISK_FILE_ID")
    )
    name = _string_value(
        raw.get("name")
        or raw.get("NAME")
        or raw.get("fileName")
        or raw.get("filename")
        or raw.get("FILE_NAME")
    )
    mime_type = _string_value(
        raw.get("type")
        or raw.get("mimeType")
        or raw.get("mime_type")
        or raw.get("contentType")
        or raw.get("CONTENT_TYPE")
    )
    download_url = _string_value(
        raw.get("urlDownload")
        or raw.get("downloadUrl")
        or raw.get("DOWNLOAD_URL")
        or raw.get("url")
        or raw.get("URL")
        or raw.get("link")
        or raw.get("LINK")
    )
    if not (file_id or name or download_url):
        return None
    if not name and download_url:
        name = PurePosixPath(download_url.split("?", 1)[0]).name
    return BitrixAttachment(
        file_id=file_id,
        name=name,
        mime_type=mime_type,
        download_url=download_url,
        is_image=_is_image_attachment(name=name, mime_type=mime_type, raw_type=raw.get("type")),
    )


def _deduplicate_attachments(attachments: list[BitrixAttachment]) -> list[BitrixAttachment]:
    result: list[BitrixAttachment] = []
    seen: set[tuple[str, str, str]] = set()
    for attachment in attachments:
        key = (attachment.file_id, attachment.name, attachment.download_url)
        if key in seen:
            continue
        seen.add(key)
        result.append(attachment)
    return result


def _is_image_attachment(*, name: str, mime_type: str, raw_type: Any) -> bool:
    normalized_type = _string_value(raw_type).lower()
    normalized_mime = mime_type.lower()
    normalized_name = name.lower()
    return (
        normalized_mime.startswith("image/")
        or normalized_type in {"image", "photo", "picture"}
        or normalized_name.endswith((".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".heic"))
    )


def _author_name(user: dict[str, Any], fallback_id: str) -> str:
    first_name = _clean_optional(
        user.get("firstName") or user.get("first_name") or user.get("NAME")
    )
    last_name = _clean_optional(
        user.get("lastName") or user.get("last_name") or user.get("LAST_NAME")
    )
    full_name = " ".join(part for part in (last_name, first_name) if part)
    if full_name:
        return full_name

    name = _clean_optional(user.get("name") or user.get("NAME"))
    if name:
        return name

    return f"Bitrix user {fallback_id}"


def _string_value(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _clean_optional(value: Any) -> str:
    return _string_value(value)


def _normalize_text(value: str) -> str:
    text = unescape(value).strip()
    return _clean_bitrix_text_markup(text)


def _clean_bitrix_text_markup(text: str) -> str:
    text = BITRIX_LABELED_URL_TAG_RE.sub(_replace_labeled_url_tag, text)
    return BITRIX_URL_TAG_RE.sub(lambda match: match.group(1).strip(), text)


def _replace_labeled_url_tag(match: re.Match[str]) -> str:
    url = match.group(1).strip()
    label = match.group(2).strip()
    if not label:
        return url
    if label == url:
        return url
    return f"{label} ({url})"
