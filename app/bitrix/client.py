from typing import Any, Protocol

import aiohttp


class BitrixClientError(RuntimeError):
    pass


class _PostResponse(Protocol):
    status: int

    async def __aenter__(self) -> "_PostResponse": ...

    async def __aexit__(self, exc_type, exc, tb) -> None: ...

    async def json(self) -> dict[str, Any]: ...

    async def text(self) -> str: ...


class _PostSession(Protocol):
    def post(self, url: str, *, json: dict[str, Any] | None = None) -> _PostResponse: ...


class BitrixClient:
    def __init__(self, rest_base_url: str, *, session: _PostSession | None = None) -> None:
        self._rest_base_url = rest_base_url.rstrip("/") + "/"
        self._session = session

    async def profile(self) -> dict[str, Any]:
        result = await self.call("profile")
        if not isinstance(result, dict):
            raise BitrixClientError("Bitrix profile returned an unexpected payload")
        return result

    async def im_event_subscribe(self) -> dict[str, Any]:
        result = await self.call("im.v2.Event.subscribe")
        if isinstance(result, dict):
            return result
        return {"result": result}

    async def im_event_get(self, *, offset: str | None = None) -> list[dict[str, Any]]:
        params = {"offset": offset} if offset is not None else {}
        result = await self.call("im.v2.Event.get", params)
        if isinstance(result, list):
            return [event for event in result if isinstance(event, dict)]
        if isinstance(result, dict):
            events = result.get("events") or result.get("items") or result.get("result") or []
            if isinstance(events, list):
                return [event for event in events if isinstance(event, dict)]
        raise BitrixClientError("Bitrix event polling returned an unexpected payload")

    async def user_get(self, user_id: str) -> dict[str, Any] | None:
        result = await self.call("user.get", {"ID": user_id})
        if isinstance(result, list):
            users = [user for user in result if isinstance(user, dict)]
            return users[0] if users else None
        if isinstance(result, dict):
            return result
        return None

    async def im_file_download(self, *, dialog_id: str, file_id: str) -> str | None:
        normalized_file_id: int | str = int(file_id) if file_id.isdigit() else file_id
        result = await self.call(
            "im.v2.File.download",
            {"dialogId": dialog_id, "fileId": normalized_file_id},
        )
        if isinstance(result, dict) and isinstance(result.get("downloadUrl"), str):
            return result["downloadUrl"]
        return None

    async def disk_file_get(self, *, file_id: str) -> dict[str, Any] | None:
        normalized_file_id: int | str = int(file_id) if file_id.isdigit() else file_id
        result = await self.call("disk.file.get", {"id": normalized_file_id})
        if isinstance(result, dict):
            return result
        return None

    async def im_message_add(self, *, dialog_id: str, message: str) -> str:
        result = await self.call("im.message.add", {"DIALOG_ID": dialog_id, "MESSAGE": message})
        return str(result)

    async def im_file_upload(
        self,
        *,
        dialog_id: str,
        filename: str,
        content_base64: str,
        message: str | None = None,
    ) -> str:
        fields = {"name": filename, "content": content_base64}
        if message:
            fields["message"] = message
        result = await self.call(
            "im.v2.File.upload",
            {"dialogId": dialog_id, "fields": fields},
        )
        if isinstance(result, dict) and result.get("messageId") is not None:
            return str(result["messageId"])
        raise BitrixClientError("Bitrix file upload returned an unexpected payload")

    async def im_message_update(self, *, message_id: str, message: str) -> None:
        await self.call("im.message.update", {"MESSAGE_ID": message_id, "MESSAGE": message})

    async def im_message_delete(self, *, message_id: str) -> None:
        await self.call("im.message.delete", {"MESSAGE_ID": message_id})

    async def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        url = f"{self._rest_base_url}{method}.json"
        payload = params or {}
        if self._session is not None:
            return await self._call_with_session(self._session, url, payload)

        async with aiohttp.ClientSession() as session:
            return await self._call_with_session(session, url, payload)

    async def _call_with_session(
        self,
        session: _PostSession,
        url: str,
        payload: dict[str, Any],
    ) -> Any:
        async with session.post(url, json=payload) as response:
            if response.status >= 400:
                body = await response.text()
                raise BitrixClientError(f"Bitrix REST HTTP {response.status}: {body[:200]}")

            data = await response.json()

        if "error" in data:
            error = data.get("error") or "unknown_error"
            description = data.get("error_description") or ""
            raise BitrixClientError(f"Bitrix REST error {error}: {description}")

        return data.get("result")
