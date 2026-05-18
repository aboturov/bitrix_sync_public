from dataclasses import replace
from types import SimpleNamespace

import pytest

import app.sync.bitrix_forwarder as bitrix_forwarder
from app.bitrix.client import BitrixClientError
from app.sync.bitrix_forwarder import BitrixMessageForwarder
from app.sync.bitrix_messages import BitrixAttachment, BitrixMessageEvent
from app.telegram.client import TelegramClientError


class FakeBitrixClient:
    def __init__(self) -> None:
        self.downloaded_files: list[tuple[str, str]] = []
        self.disk_files: dict[str, dict] = {}
        self.missing_file_ids: set[str] = set()

    async def user_get(self, user_id: str) -> dict | None:
        return {
            "id": user_id,
            "firstName": "Иван",
            "lastName": "Петров",
        }

    async def im_file_download(self, *, dialog_id: str, file_id: str) -> str | None:
        self.downloaded_files.append((dialog_id, file_id))
        if file_id in self.missing_file_ids:
            raise BitrixClientError(
                'Bitrix REST HTTP 400: {"error":"FILE_NOT_FOUND",'
                '"error_description":"File not found"}'
            )
        return f"https://example.invalid/downloaded/{file_id}"

    async def disk_file_get(self, *, file_id: str) -> dict | None:
        return self.disk_files.get(file_id)


class FakeTelegramClient:
    def __init__(self, *, fail_unpin: bool = False, fail_url_fetch: bool = False) -> None:
        self.fail_unpin = fail_unpin
        self.fail_url_fetch = fail_url_fetch
        self.created_topics: list[tuple[str, str]] = []
        self.unpinned_topics: list[tuple[str, int]] = []
        self.sent_messages: list[tuple[str, int | None, str]] = []
        self.sent_photos: list[tuple[str, int | None, str, str | None]] = []
        self.sent_photo_files: list[tuple[str, int | None, bytes, str, str | None]] = []
        self.sent_documents: list[tuple[str, int | None, str, str | None]] = []
        self.sent_document_files: list[tuple[str, int | None, bytes, str, str | None]] = []
        self.edited_messages: list[tuple[str, int, str, str | None]] = []
        self.edited_captions: list[tuple[str, int, str, str | None]] = []
        self.fail_text_edit_with_no_text = False

    async def create_forum_topic(self, *, chat_id: str, name: str) -> int:
        self.created_topics.append((chat_id, name))
        return 42

    async def edit_forum_topic(self, *, chat_id: str, message_thread_id: int, name: str) -> None:
        pass

    async def unpin_all_forum_topic_messages(self, *, chat_id: str, message_thread_id: int) -> None:
        if self.fail_unpin:
            raise TelegramClientError("Bad Request: message to unpin not found")
        self.unpinned_topics.append((chat_id, message_thread_id))

    async def send_message(
        self,
        *,
        chat_id: str,
        text: str,
        message_thread_id: int | None = None,
    ) -> int:
        self.sent_messages.append((chat_id, message_thread_id, text))
        return 100

    async def send_photo(
        self,
        *,
        chat_id: str,
        photo: str,
        caption: str | None = None,
        message_thread_id: int | None = None,
    ) -> int:
        if self.fail_url_fetch:
            raise TelegramClientError("Bad Request: failed to get HTTP URL content")
        self.sent_photos.append((chat_id, message_thread_id, photo, caption))
        return 101

    async def send_photo_file(
        self,
        *,
        chat_id: str,
        photo: bytes,
        filename: str,
        caption: str | None = None,
        message_thread_id: int | None = None,
    ) -> int:
        self.sent_photo_files.append((chat_id, message_thread_id, photo, filename, caption))
        return 103

    async def send_document(
        self,
        *,
        chat_id: str,
        document: str,
        caption: str | None = None,
        message_thread_id: int | None = None,
    ) -> int:
        if self.fail_url_fetch:
            raise TelegramClientError("Bad Request: failed to get HTTP URL content")
        self.sent_documents.append((chat_id, message_thread_id, document, caption))
        return 102

    async def send_document_file(
        self,
        *,
        chat_id: str,
        document: bytes,
        filename: str,
        caption: str | None = None,
        message_thread_id: int | None = None,
    ) -> int:
        self.sent_document_files.append((chat_id, message_thread_id, document, filename, caption))
        return 104

    async def edit_message_text(
        self,
        *,
        chat_id: str,
        message_id: int,
        text: str,
        parse_mode: str | None = None,
    ) -> None:
        if self.fail_text_edit_with_no_text:
            raise TelegramClientError(
                'Telegram Bot API HTTP 400: {"ok":false,"error_code":400,'
                '"description":"Bad Request: there is no text in the message to edit"}'
            )
        self.edited_messages.append((chat_id, message_id, text, parse_mode))

    async def edit_message_caption(
        self,
        *,
        chat_id: str,
        message_id: int,
        caption: str,
        parse_mode: str | None = None,
    ) -> None:
        self.edited_captions.append((chat_id, message_id, caption, parse_mode))


class FakeStore:
    def __init__(self) -> None:
        self.mapping = None
        self.message_link = None
        self.created_links = []

    async def get_chat_mapping(self, bitrix_chat_id: str):
        return self.mapping

    async def create_chat_mapping(
        self,
        *,
        bitrix_chat_id: str,
        bitrix_dialog_id: str,
        telegram_chat_id: str,
        telegram_topic_id: int,
        display_name: str,
    ) -> None:
        self.mapping = SimpleNamespace(
            bitrix_chat_id=bitrix_chat_id,
            bitrix_dialog_id=bitrix_dialog_id,
            telegram_chat_id=telegram_chat_id,
            telegram_topic_id=telegram_topic_id,
            display_name=display_name,
        )

    async def update_chat_mapping_display_name(
        self,
        *,
        bitrix_chat_id: str,
        display_name: str,
    ) -> None:
        self.mapping.display_name = display_name

    async def get_message_link(self, *, bitrix_chat_id: str, bitrix_message_id: str):
        return self.message_link

    async def create_message_link(self, **kwargs) -> None:
        self.created_links.append(kwargs)


@pytest.fixture
def private_message() -> BitrixMessageEvent:
    return BitrixMessageEvent(
        event_id="1",
        event_type="ONIMV2MESSAGEADD",
        message_id="100",
        chat_id="200",
        dialog_id="300",
        chat_name="",
        chat_type="private",
        message_type="P",
        author_id="300",
        author_name="Петров Иван",
        text="Привет",
        is_private=True,
    )


@pytest.mark.asyncio
async def test_new_topic_is_unpinned_after_creation(private_message: BitrixMessageEvent):
    telegram = FakeTelegramClient()
    forwarder = BitrixMessageForwarder(
        bitrix_client=FakeBitrixClient(),
        telegram_client=telegram,
        store=FakeStore(),
        telegram_chat_id="-1001",
        self_user_id="1001",
    )

    await forwarder.ensure_mapping(private_message)

    assert telegram.created_topics == [("-1001", "Петров Иван")]
    assert telegram.unpinned_topics == [("-1001", 42)]


@pytest.mark.asyncio
async def test_unpin_failure_does_not_block_topic_creation(private_message: BitrixMessageEvent):
    telegram = FakeTelegramClient(fail_unpin=True)
    forwarder = BitrixMessageForwarder(
        bitrix_client=FakeBitrixClient(),
        telegram_client=telegram,
        store=FakeStore(),
        telegram_chat_id="-1001",
        self_user_id="1001",
    )

    mapping = await forwarder.ensure_mapping(private_message)

    assert mapping.telegram_topic_id == 42


@pytest.mark.asyncio
async def test_existing_telegram_to_bitrix_deleted_link_suppresses_echo(
    private_message: BitrixMessageEvent,
):
    store = FakeStore()
    store.message_link = SimpleNamespace(
        direction="telegram_to_bitrix_deleted",
        bitrix_chat_id=private_message.chat_id,
        bitrix_message_id=private_message.message_id,
        telegram_chat_id="-1001",
        telegram_topic_id=42,
        telegram_message_id=100,
    )
    telegram = FakeTelegramClient()
    forwarder = BitrixMessageForwarder(
        bitrix_client=FakeBitrixClient(),
        telegram_client=telegram,
        store=store,
        telegram_chat_id="-1001",
        self_user_id="1001",
    )

    await forwarder.forward_new_message(private_message)

    assert telegram.sent_messages == []
    assert store.created_links == []


@pytest.mark.asyncio
async def test_telegram_to_bitrix_link_suppresses_update_echo(
    private_message: BitrixMessageEvent,
):
    store = FakeStore()
    store.message_link = SimpleNamespace(
        direction="telegram_to_bitrix",
        bitrix_chat_id=private_message.chat_id,
        bitrix_message_id=private_message.message_id,
        telegram_chat_id="-1001",
        telegram_topic_id=42,
        telegram_message_id=100,
    )
    telegram = FakeTelegramClient()
    forwarder = BitrixMessageForwarder(
        bitrix_client=FakeBitrixClient(),
        telegram_client=telegram,
        store=store,
        telegram_chat_id="-1001",
        self_user_id="1001",
    )

    await forwarder.edit_existing_message(private_message, text="Привет 2")

    assert telegram.edited_messages == []


@pytest.mark.asyncio
async def test_telegram_to_bitrix_deleted_link_suppresses_delete_echo(
    private_message: BitrixMessageEvent,
):
    store = FakeStore()
    store.message_link = SimpleNamespace(
        direction="telegram_to_bitrix_deleted",
        bitrix_chat_id=private_message.chat_id,
        bitrix_message_id=private_message.message_id,
        telegram_chat_id="-1001",
        telegram_topic_id=42,
        telegram_message_id=100,
    )
    telegram = FakeTelegramClient()
    forwarder = BitrixMessageForwarder(
        bitrix_client=FakeBitrixClient(),
        telegram_client=telegram,
        store=store,
        telegram_chat_id="-1001",
        self_user_id="1001",
    )

    await forwarder.edit_existing_message(
        private_message,
        text="<s>Привет</s>\n\n<i>deleted</i>",
        parse_mode="HTML",
    )

    assert telegram.edited_messages == []


@pytest.mark.asyncio
async def test_media_message_update_falls_back_to_edit_caption(
    private_message: BitrixMessageEvent,
):
    store = FakeStore()
    store.message_link = SimpleNamespace(
        direction="bitrix_to_telegram",
        bitrix_chat_id=private_message.chat_id,
        bitrix_message_id=private_message.message_id,
        telegram_chat_id="-1001",
        telegram_topic_id=42,
        telegram_message_id=100,
    )
    telegram = FakeTelegramClient()
    telegram.fail_text_edit_with_no_text = True
    forwarder = BitrixMessageForwarder(
        bitrix_client=FakeBitrixClient(),
        telegram_client=telegram,
        store=store,
        telegram_chat_id="-1001",
        self_user_id="1001",
    )

    message = replace(
        private_message,
        text="",
        author_id="1001",
        attachments=(_image_attachment(),),
    )

    await forwarder.edit_existing_message(message, text="📎 1 файл")

    assert telegram.edited_messages == []
    assert telegram.edited_captions == [("-1001", 100, "↗️ Петров Иван", None)]


def _forwarder(
    telegram: FakeTelegramClient,
    store: FakeStore | None = None,
    bitrix: FakeBitrixClient | None = None,
) -> BitrixMessageForwarder:
    return BitrixMessageForwarder(
        bitrix_client=bitrix or FakeBitrixClient(),
        telegram_client=telegram,
        store=store or FakeStore(),
        telegram_chat_id="-1001",
        self_user_id="1001",
    )


def _image_attachment(name: str = "screenshot.png") -> BitrixAttachment:
    return BitrixAttachment(
        file_id="321",
        name=name,
        mime_type="image/png",
        download_url=f"https://example.invalid/{name}",
        is_image=True,
    )


def _document_attachment(name: str = "report.pdf") -> BitrixAttachment:
    return BitrixAttachment(
        file_id="322",
        name=name,
        mime_type="application/pdf",
        download_url=f"https://example.invalid/{name}",
        is_image=False,
    )


def _document_attachment_without_url(name: str = "report.pdf") -> BitrixAttachment:
    return BitrixAttachment(
        file_id="322",
        name=name,
        mime_type="application/pdf",
        download_url="",
        is_image=False,
    )


def _unknown_attachment_without_url() -> BitrixAttachment:
    return BitrixAttachment(
        file_id="3461430",
        name="",
        mime_type="",
        download_url="",
        is_image=False,
    )


def _text_attachment_without_url() -> BitrixAttachment:
    return BitrixAttachment(
        file_id="3461434",
        name="",
        mime_type="",
        download_url="",
        is_image=False,
    )


@pytest.mark.asyncio
async def test_missing_bitrix_attachment_sends_deleted_attachment_marker(
    private_message: BitrixMessageEvent,
):
    bitrix = FakeBitrixClient()
    bitrix.missing_file_ids.add("322")
    telegram = FakeTelegramClient()
    message = replace(private_message, text="", attachments=(_document_attachment_without_url(),))

    await _forwarder(telegram, bitrix=bitrix).forward_new_message(message)

    assert bitrix.downloaded_files == [("300", "322")]
    assert telegram.sent_messages == [("-1001", 42, "Петров Иван: 📎 <Вложение удалено>")]
    assert telegram.sent_photos == []
    assert telegram.sent_documents == []


@pytest.mark.asyncio
async def test_missing_bitrix_attachment_marker_is_appended_to_text(
    private_message: BitrixMessageEvent,
):
    bitrix = FakeBitrixClient()
    bitrix.missing_file_ids.add("322")
    telegram = FakeTelegramClient()
    message = replace(private_message, attachments=(_document_attachment_without_url(),))

    await _forwarder(telegram, bitrix=bitrix).forward_new_message(message)

    assert telegram.sent_messages == [
        ("-1001", 42, "Петров Иван: Привет\n\n📎 <Вложение удалено>")
    ]


@pytest.mark.asyncio
async def test_single_attachment_without_url_uses_bitrix_download_link(
    private_message: BitrixMessageEvent,
):
    bitrix = FakeBitrixClient()
    telegram = FakeTelegramClient()
    message = replace(private_message, attachments=(_document_attachment_without_url(),))

    await _forwarder(telegram, bitrix=bitrix).forward_new_message(message)

    assert bitrix.downloaded_files == [("300", "322")]
    assert telegram.sent_documents == [
        ("-1001", 42, "https://example.invalid/downloaded/322", "Петров Иван: Привет")
    ]


@pytest.mark.asyncio
async def test_unknown_downloaded_image_attachment_is_sent_as_photo(
    private_message: BitrixMessageEvent,
    monkeypatch: pytest.MonkeyPatch,
):
    async def fake_download_url_content_type(download_url: str) -> str:
        assert download_url == "https://example.invalid/downloaded/3461430"
        return "image/png"

    monkeypatch.setattr(
        bitrix_forwarder,
        "_download_url_content_type",
        fake_download_url_content_type,
    )
    bitrix = FakeBitrixClient()
    telegram = FakeTelegramClient()
    message = replace(private_message, attachments=(_unknown_attachment_without_url(),))

    await _forwarder(telegram, bitrix=bitrix).forward_new_message(message)

    assert bitrix.downloaded_files == [("300", "3461430")]
    assert telegram.sent_photos == [
        ("-1001", 42, "https://example.invalid/downloaded/3461430", "Петров Иван: Привет")
    ]
    assert telegram.sent_documents == []


@pytest.mark.asyncio
async def test_unknown_downloaded_text_attachment_is_uploaded_with_inferred_extension(
    private_message: BitrixMessageEvent,
    monkeypatch: pytest.MonkeyPatch,
):
    async def fake_download_url_content_type(download_url: str) -> str:
        assert download_url == "https://example.invalid/downloaded/3461434"
        return "text/plain"

    async def fake_download_url_content(download_url: str) -> bytes:
        assert download_url == "https://example.invalid/downloaded/3461434"
        return b"hello"

    monkeypatch.setattr(
        bitrix_forwarder,
        "_download_url_content_type",
        fake_download_url_content_type,
    )
    monkeypatch.setattr(bitrix_forwarder, "_download_url_content", fake_download_url_content)
    bitrix = FakeBitrixClient()
    bitrix.disk_files["3461434"] = {"NAME": "CI logs.txt"}
    telegram = FakeTelegramClient()
    message = replace(private_message, attachments=(_text_attachment_without_url(),))

    await _forwarder(telegram, bitrix=bitrix).forward_new_message(message)

    assert bitrix.downloaded_files == [("300", "3461434")]
    assert telegram.sent_documents == []
    assert telegram.sent_document_files == [
        ("-1001", 42, b"hello", "CI logs.txt", "Петров Иван: Привет")
    ]


@pytest.mark.asyncio
async def test_failed_telegram_url_fetch_uploads_photo_file(
    private_message: BitrixMessageEvent,
    monkeypatch: pytest.MonkeyPatch,
):
    async def fake_download_url_content(download_url: str) -> bytes:
        assert download_url == "https://example.invalid/screenshot.png"
        return b"PNG"

    monkeypatch.setattr(bitrix_forwarder, "_download_url_content", fake_download_url_content)
    telegram = FakeTelegramClient(fail_url_fetch=True)
    message = replace(private_message, attachments=(_image_attachment(),))

    await _forwarder(telegram).forward_new_message(message)

    assert telegram.sent_photos == []
    assert telegram.sent_photo_files == [
        ("-1001", 42, b"PNG", "screenshot.png", "Петров Иван: Привет")
    ]


@pytest.mark.asyncio
async def test_single_image_attachment_is_sent_as_photo_with_caption(
    private_message: BitrixMessageEvent,
):
    telegram = FakeTelegramClient()
    message = replace(private_message, attachments=(_image_attachment(),))

    await _forwarder(telegram).forward_new_message(message)

    assert telegram.sent_photos == [
        ("-1001", 42, "https://example.invalid/screenshot.png", "Петров Иван: Привет")
    ]
    assert telegram.sent_messages == []
    assert telegram.sent_documents == []


@pytest.mark.asyncio
async def test_single_document_attachment_is_sent_as_document_with_caption(
    private_message: BitrixMessageEvent,
):
    telegram = FakeTelegramClient()
    message = replace(private_message, attachments=(_document_attachment(),))

    await _forwarder(telegram).forward_new_message(message)

    assert telegram.sent_documents == [
        ("-1001", 42, "https://example.invalid/report.pdf", "Петров Иван: Привет")
    ]
    assert telegram.sent_messages == []
    assert telegram.sent_photos == []


@pytest.mark.asyncio
async def test_multiple_attachments_send_first_photo_and_mention_remaining_count(
    private_message: BitrixMessageEvent,
):
    telegram = FakeTelegramClient()
    message = replace(
        private_message,
        attachments=(
            _document_attachment("report.pdf"),
            _image_attachment("screenshot.png"),
            _document_attachment("extra.txt"),
        ),
    )

    await _forwarder(telegram).forward_new_message(message)

    assert telegram.sent_photos == [
        (
            "-1001",
            42,
            "https://example.invalid/screenshot.png",
            "Петров Иван: Привет\n\n📎 ещё 2 вложения",
        )
    ]
    assert telegram.sent_messages == []
    assert telegram.sent_documents == []


@pytest.mark.asyncio
async def test_multiple_non_image_attachments_send_text_with_attachment_count(
    private_message: BitrixMessageEvent,
):
    telegram = FakeTelegramClient()
    message = replace(
        private_message,
        attachments=(_document_attachment("report.pdf"), _document_attachment("extra.txt")),
    )

    await _forwarder(telegram).forward_new_message(message)

    assert telegram.sent_messages == [("-1001", 42, "Петров Иван: Привет\n\n📎 2 вложения")]
    assert telegram.sent_photos == []
    assert telegram.sent_documents == []


@pytest.mark.asyncio
async def test_attachment_caption_is_truncated_but_preserves_remaining_count(
    private_message: BitrixMessageEvent,
):
    telegram = FakeTelegramClient()
    long_text = "x" * 2000
    message = replace(
        private_message,
        text=long_text,
        attachments=(_image_attachment("one.png"), _document_attachment("two.pdf")),
    )

    await _forwarder(telegram).forward_new_message(message)

    caption = telegram.sent_photos[0][3]
    assert caption is not None
    assert len(caption) <= 1024
    assert caption.endswith("...\n\n📎 ещё 1 вложение")
