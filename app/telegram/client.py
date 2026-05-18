from typing import Any, Protocol

import aiohttp


class TelegramClientError(RuntimeError):
    pass


def is_message_not_modified_error(error: BaseException) -> bool:
    return "message is not modified" in str(error).lower()


def is_no_text_to_edit_error(error: BaseException) -> bool:
    return "there is no text in the message to edit" in str(error).lower()


class _PostResponse(Protocol):
    status: int

    async def __aenter__(self) -> "_PostResponse": ...

    async def __aexit__(self, exc_type, exc, tb) -> None: ...

    async def json(self) -> dict[str, Any]: ...

    async def text(self) -> str: ...


class _PostSession(Protocol):
    def post(self, url: str, *, json: dict[str, Any] | None = None) -> _PostResponse: ...


class TelegramClient:
    def __init__(self, bot_token: str, *, session: _PostSession | None = None) -> None:
        self._bot_token = bot_token
        self._base_url = f"https://api.telegram.org/bot{bot_token}/"
        self._file_base_url = f"https://api.telegram.org/file/bot{bot_token}/"
        self._session = session

    async def create_forum_topic(self, *, chat_id: str, name: str) -> int:
        result = await self.call("createForumTopic", {"chat_id": chat_id, "name": name[:128]})
        if isinstance(result, dict) and isinstance(result.get("message_thread_id"), int):
            return result["message_thread_id"]
        raise TelegramClientError("Telegram createForumTopic returned an unexpected payload")

    async def edit_forum_topic(self, *, chat_id: str, message_thread_id: int, name: str) -> None:
        await self.call(
            "editForumTopic",
            {"chat_id": chat_id, "message_thread_id": message_thread_id, "name": name[:128]},
        )

    async def unpin_all_forum_topic_messages(
        self,
        *,
        chat_id: str,
        message_thread_id: int,
    ) -> None:
        await self.call(
            "unpinAllForumTopicMessages",
            {"chat_id": chat_id, "message_thread_id": message_thread_id},
        )

    async def send_message(
        self,
        *,
        chat_id: str,
        text: str,
        message_thread_id: int | None = None,
    ) -> int:
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text}
        if message_thread_id is not None:
            payload["message_thread_id"] = message_thread_id
        result = await self.call("sendMessage", payload)
        if isinstance(result, dict) and isinstance(result.get("message_id"), int):
            return result["message_id"]
        raise TelegramClientError("Telegram sendMessage returned an unexpected payload")

    async def send_photo(
        self,
        *,
        chat_id: str,
        photo: str,
        caption: str | None = None,
        message_thread_id: int | None = None,
    ) -> int:
        payload: dict[str, Any] = {"chat_id": chat_id, "photo": photo}
        if caption:
            payload["caption"] = caption
        if message_thread_id is not None:
            payload["message_thread_id"] = message_thread_id
        result = await self.call("sendPhoto", payload)
        if isinstance(result, dict) and isinstance(result.get("message_id"), int):
            return result["message_id"]
        raise TelegramClientError("Telegram sendPhoto returned an unexpected payload")

    async def send_photo_file(
        self,
        *,
        chat_id: str,
        photo: bytes,
        filename: str,
        caption: str | None = None,
        message_thread_id: int | None = None,
    ) -> int:
        fields: dict[str, Any] = {"chat_id": chat_id}
        if caption:
            fields["caption"] = caption
        if message_thread_id is not None:
            fields["message_thread_id"] = str(message_thread_id)
        result = await self.call_multipart("sendPhoto", fields, "photo", photo, filename)
        if isinstance(result, dict) and isinstance(result.get("message_id"), int):
            return result["message_id"]
        raise TelegramClientError("Telegram sendPhoto returned an unexpected payload")

    async def send_document(
        self,
        *,
        chat_id: str,
        document: str,
        caption: str | None = None,
        message_thread_id: int | None = None,
    ) -> int:
        payload: dict[str, Any] = {"chat_id": chat_id, "document": document}
        if caption:
            payload["caption"] = caption
        if message_thread_id is not None:
            payload["message_thread_id"] = message_thread_id
        result = await self.call("sendDocument", payload)
        if isinstance(result, dict) and isinstance(result.get("message_id"), int):
            return result["message_id"]
        raise TelegramClientError("Telegram sendDocument returned an unexpected payload")

    async def send_document_file(
        self,
        *,
        chat_id: str,
        document: bytes,
        filename: str,
        caption: str | None = None,
        message_thread_id: int | None = None,
    ) -> int:
        fields: dict[str, Any] = {"chat_id": chat_id}
        if caption:
            fields["caption"] = caption
        if message_thread_id is not None:
            fields["message_thread_id"] = str(message_thread_id)
        result = await self.call_multipart("sendDocument", fields, "document", document, filename)
        if isinstance(result, dict) and isinstance(result.get("message_id"), int):
            return result["message_id"]
        raise TelegramClientError("Telegram sendDocument returned an unexpected payload")

    async def download_file(self, *, file_id: str) -> bytes:
        result = await self.call("getFile", {"file_id": file_id})
        if not isinstance(result, dict) or not isinstance(result.get("file_path"), str):
            raise TelegramClientError("Telegram getFile returned an unexpected payload")

        url = f"{self._file_base_url}{result['file_path']}"
        async with aiohttp.ClientSession() as session:
            async with session.get(url) as response:
                if response.status >= 400:
                    body = await response.text()
                    raise TelegramClientError(
                        f"Telegram file download HTTP {response.status}: {body[:200]}"
                    )
                return await response.read()

    async def edit_message_text(
        self,
        *,
        chat_id: str,
        message_id: int,
        text: str,
        parse_mode: str | None = None,
    ) -> None:
        payload: dict[str, Any] = {"chat_id": chat_id, "message_id": message_id, "text": text}
        if parse_mode:
            payload["parse_mode"] = parse_mode
        await self.call("editMessageText", payload)

    async def edit_message_caption(
        self,
        *,
        chat_id: str,
        message_id: int,
        caption: str,
        parse_mode: str | None = None,
    ) -> None:
        payload: dict[str, Any] = {"chat_id": chat_id, "message_id": message_id, "caption": caption}
        if parse_mode:
            payload["parse_mode"] = parse_mode
        await self.call("editMessageCaption", payload)

    async def call(self, method: str, payload: dict[str, Any]) -> Any:
        url = f"{self._base_url}{method}"
        if self._session is not None:
            return await self._call_with_session(self._session, url, payload)

        async with aiohttp.ClientSession() as session:
            return await self._call_with_session(session, url, payload)

    async def call_multipart(
        self,
        method: str,
        fields: dict[str, Any],
        file_field: str,
        file_content: bytes,
        filename: str,
    ) -> Any:
        url = f"{self._base_url}{method}"
        form = aiohttp.FormData()
        for key, value in fields.items():
            form.add_field(key, str(value))
        form.add_field(file_field, file_content, filename=filename)

        async with aiohttp.ClientSession() as session:
            async with session.post(url, data=form) as response:
                if response.status >= 400:
                    body = await response.text()
                    raise TelegramClientError(
                        f"Telegram Bot API HTTP {response.status}: {body[:200]}"
                    )
                data = await response.json()

        if not data.get("ok"):
            description = data.get("description") or "unknown_error"
            raise TelegramClientError(f"Telegram Bot API error: {description}")
        return data.get("result")

    async def _call_with_session(
        self,
        session: _PostSession,
        url: str,
        payload: dict[str, Any],
    ) -> Any:
        async with session.post(url, json=payload) as response:
            if response.status >= 400:
                body = await response.text()
                raise TelegramClientError(f"Telegram Bot API HTTP {response.status}: {body[:200]}")
            data = await response.json()

        if not data.get("ok"):
            description = data.get("description") or "unknown_error"
            raise TelegramClientError(f"Telegram Bot API error: {description}")
        return data.get("result")
