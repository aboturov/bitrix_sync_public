import pytest

from app.bitrix.client import BitrixClient, BitrixClientError


class FakeResponse:
    def __init__(self, payload: dict, *, status: int = 200) -> None:
        self._payload = payload
        self.status = status

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return None

    async def json(self) -> dict:
        return self._payload

    async def text(self) -> str:
        return "response body"


class FakeSession:
    def __init__(self, response: FakeResponse) -> None:
        self.response = response
        self.requests: list[tuple[str, dict | None]] = []

    def post(self, url: str, *, json: dict | None = None):
        self.requests.append((url, json))
        return self.response


@pytest.mark.asyncio
async def test_bitrix_client_calls_method_urls_without_logging_rest_secret():
    session = FakeSession(FakeResponse({"result": {"ID": "42"}}))
    client = BitrixClient("https://example.bitrix24.ru/rest/1/secret-code/", session=session)

    result = await client.profile()

    assert result == {"ID": "42"}
    assert session.requests == [("https://example.bitrix24.ru/rest/1/secret-code/profile.json", {})]


@pytest.mark.asyncio
async def test_bitrix_client_raises_redacted_error_for_bitrix_error_payload():
    session = FakeSession(FakeResponse({"error": "INVALID_TOKEN", "error_description": "bad"}))
    client = BitrixClient("https://example.bitrix24.ru/rest/1/secret-code/", session=session)

    with pytest.raises(BitrixClientError) as exc_info:
        await client.im_event_get(offset="123")

    assert "INVALID_TOKEN" in str(exc_info.value)
    assert "secret-code" not in str(exc_info.value)
    assert session.requests == [
        ("https://example.bitrix24.ru/rest/1/secret-code/im.v2.Event.get.json", {"offset": "123"})
    ]


@pytest.mark.asyncio
async def test_bitrix_client_subscribe_and_event_get_use_expected_methods():
    session = FakeSession(FakeResponse({"result": [
        {"id": "evt-1", "eventName": "ONIMV2MESSAGEADD", "offset": "10"}
    ]}))
    client = BitrixClient("https://example.bitrix24.ru/rest/1/secret-code/", session=session)

    await client.im_event_subscribe()
    events = await client.im_event_get()

    assert events == [{"id": "evt-1", "eventName": "ONIMV2MESSAGEADD", "offset": "10"}]
    assert session.requests == [
        ("https://example.bitrix24.ru/rest/1/secret-code/im.v2.Event.subscribe.json", {}),
        ("https://example.bitrix24.ru/rest/1/secret-code/im.v2.Event.get.json", {}),
    ]


@pytest.mark.asyncio
async def test_bitrix_client_sends_im_message_to_dialog():
    session = FakeSession(FakeResponse({"result": 9001}))
    client = BitrixClient("https://example.bitrix24.ru/rest/1/secret-code/", session=session)

    message_id = await client.im_message_add(dialog_id="1924", message="Ответ из Telegram")

    assert message_id == "9001"
    assert session.requests == [
        (
            "https://example.bitrix24.ru/rest/1/secret-code/im.message.add.json",
            {"DIALOG_ID": "1924", "MESSAGE": "Ответ из Telegram"},
        )
    ]


@pytest.mark.asyncio
async def test_bitrix_client_uploads_im_file_to_dialog():
    session = FakeSession(FakeResponse({"result": {"messageId": 9002}}))
    client = BitrixClient("https://example.bitrix24.ru/rest/1/secret-code/", session=session)

    message_id = await client.im_file_upload(
        dialog_id="1924",
        filename="report.pdf",
        content_base64="SGVsbG8=",
        message="Смотри файл",
    )

    assert message_id == "9002"
    assert session.requests == [
        (
            "https://example.bitrix24.ru/rest/1/secret-code/im.v2.File.upload.json",
            {
                "dialogId": "1924",
                "fields": {
                    "name": "report.pdf",
                    "content": "SGVsbG8=",
                    "message": "Смотри файл",
                },
            },
        )
    ]


@pytest.mark.asyncio
async def test_bitrix_client_updates_im_message():
    session = FakeSession(FakeResponse({"result": True}))
    client = BitrixClient("https://example.bitrix24.ru/rest/1/secret-code/", session=session)

    await client.im_message_update(message_id="9001", message="Исправленный ответ")

    assert session.requests == [
        (
            "https://example.bitrix24.ru/rest/1/secret-code/im.message.update.json",
            {"MESSAGE_ID": "9001", "MESSAGE": "Исправленный ответ"},
        )
    ]


@pytest.mark.asyncio
async def test_bitrix_client_downloads_im_file_link():
    session = FakeSession(FakeResponse({"result": {"downloadUrl": "https://example.invalid/dl"}}))
    client = BitrixClient("https://example.bitrix24.ru/rest/1/secret-code/", session=session)

    download_url = await client.im_file_download(dialog_id="chat5", file_id="138")

    assert download_url == "https://example.invalid/dl"
    assert session.requests == [
        (
            "https://example.bitrix24.ru/rest/1/secret-code/im.v2.File.download.json",
            {"dialogId": "chat5", "fileId": 138},
        )
    ]


@pytest.mark.asyncio
async def test_bitrix_client_gets_disk_file_metadata():
    session = FakeSession(FakeResponse({"result": {"ID": "138", "NAME": "CI logs.txt"}}))
    client = BitrixClient("https://example.bitrix24.ru/rest/1/secret-code/", session=session)

    result = await client.disk_file_get(file_id="138")

    assert result == {"ID": "138", "NAME": "CI logs.txt"}
    assert session.requests == [
        (
            "https://example.bitrix24.ru/rest/1/secret-code/disk.file.get.json",
            {"id": 138},
        )
    ]


@pytest.mark.asyncio
async def test_bitrix_client_deletes_im_message():
    session = FakeSession(FakeResponse({"result": True}))
    client = BitrixClient("https://example.bitrix24.ru/rest/1/secret-code/", session=session)

    await client.im_message_delete(message_id="9001")

    assert session.requests == [
        (
            "https://example.bitrix24.ru/rest/1/secret-code/im.message.delete.json",
            {"MESSAGE_ID": "9001"},
        )
    ]
