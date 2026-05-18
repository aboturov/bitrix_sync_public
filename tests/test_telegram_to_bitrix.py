import base64
from types import SimpleNamespace

import pytest

from app.sync.telegram_events import TelegramToBitrixProcessor, parse_telegram_topic_message


class FakeBitrixSender:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []
        self.uploaded: list[tuple[str, str, str, str | None]] = []
        self.updated: list[tuple[str, str]] = []
        self.deleted: list[str] = []

    async def im_message_add(self, *, dialog_id: str, message: str) -> str:
        self.sent.append((dialog_id, message))
        return "9001"

    async def im_file_upload(
        self,
        *,
        dialog_id: str,
        filename: str,
        content_base64: str,
        message: str | None = None,
    ) -> str:
        self.uploaded.append((dialog_id, filename, content_base64, message))
        return "9002"

    async def im_message_update(self, *, message_id: str, message: str) -> None:
        self.updated.append((message_id, message))

    async def im_message_delete(self, *, message_id: str) -> None:
        self.deleted.append(message_id)


class FakeTelegramClient:
    def __init__(self) -> None:
        self.downloaded_file_ids: list[str] = []
        self.sent_messages: list[tuple[str, int | None, str]] = []

    async def download_file(self, *, file_id: str) -> bytes:
        self.downloaded_file_ids.append(file_id)
        return b"file-bytes"

    async def send_message(
        self,
        *,
        chat_id: str,
        text: str,
        message_thread_id: int | None = None,
    ) -> int:
        self.sent_messages.append((chat_id, message_thread_id, text))
        return 7001


class FakeStore:
    def __init__(self) -> None:
        self.mapping = SimpleNamespace(
            bitrix_chat_id="115603",
            bitrix_dialog_id="1924",
            telegram_chat_id="-1001234567890",
            telegram_topic_id=2,
        )
        self.existing_link: SimpleNamespace | None = None
        self.created_links: list[dict] = []
        self.deleted_link_keys: list[tuple[str, int]] = []

    async def get_mapping_by_telegram_topic(self, *, telegram_chat_id: str, telegram_topic_id: int):
        if telegram_chat_id == "-1001234567890" and telegram_topic_id == 2:
            return self.mapping
        return None

    async def get_message_link_by_telegram_message(
        self,
        *,
        telegram_chat_id: str,
        telegram_message_id: int,
    ):
        return self.existing_link

    async def create_telegram_to_bitrix_link(
        self,
        *,
        mapping,
        telegram_message_id: int,
        bitrix_message_id: str,
        source_user_id: str | None,
    ) -> None:
        self.created_links.append(
            {
                "mapping": mapping,
                "telegram_message_id": telegram_message_id,
                "bitrix_message_id": bitrix_message_id,
                "source_user_id": source_user_id,
            }
        )

    async def mark_telegram_to_bitrix_link_deleted(
        self,
        *,
        telegram_chat_id: str,
        telegram_message_id: int,
    ) -> None:
        self.deleted_link_keys.append((telegram_chat_id, telegram_message_id))
        if self.existing_link is not None:
            self.existing_link.direction = "telegram_to_bitrix_deleted"


def test_parse_telegram_topic_message_extracts_text_and_thread():
    event = {
        "update_id": 777,
        "message": {
            "message_id": 55,
            "message_thread_id": 2,
            "chat": {"id": -1001234567890, "type": "supergroup"},
            "from": {"id": 123456789, "is_bot": False},
            "text": "Ответ из Telegram",
        },
    }

    message = parse_telegram_topic_message(event)

    assert message is not None
    assert message.telegram_chat_id == "-1001234567890"
    assert message.telegram_topic_id == 2
    assert message.telegram_message_id == 55
    assert message.sender_user_id == "123456789"
    assert message.text == "Ответ из Telegram"


def test_parse_telegram_topic_message_extracts_document_caption():
    event = {
        "update_id": 778,
        "message": {
            "message_id": 56,
            "message_thread_id": 2,
            "chat": {"id": -1001234567890, "type": "supergroup"},
            "from": {"id": 123456789, "is_bot": False},
            "caption": "Смотри файл",
            "document": {"file_id": "tg-file-1", "file_name": "report.pdf"},
        },
    }

    message = parse_telegram_topic_message(event)

    assert message is not None
    assert message.text == "Смотри файл"
    assert len(message.attachments) == 1
    assert message.attachments[0].file_id == "tg-file-1"
    assert message.attachments[0].filename == "report.pdf"
    assert message.has_multiple_attachments is False


@pytest.mark.asyncio
async def test_processor_uploads_single_telegram_document_to_bitrix_and_stores_link():
    store = FakeStore()
    bitrix = FakeBitrixSender()
    telegram = FakeTelegramClient()
    processor = TelegramToBitrixProcessor(
        bitrix_client=bitrix,
        store=store,
        telegram_client=telegram,
    )

    await processor.process_update(
        {
            "update_id": 778,
            "message": {
                "message_id": 56,
                "message_thread_id": 2,
                "chat": {"id": -1001234567890},
                "from": {"id": 123456789, "is_bot": False},
                "caption": "Смотри файл",
                "document": {"file_id": "tg-file-1", "file_name": "report.pdf"},
            },
        }
    )

    assert telegram.downloaded_file_ids == ["tg-file-1"]
    assert bitrix.sent == []
    assert bitrix.uploaded == [
        ("1924", "report.pdf", base64.b64encode(b"file-bytes").decode("ascii"), "Смотри файл")
    ]
    assert store.created_links == [
        {
            "mapping": store.mapping,
            "telegram_message_id": 56,
            "bitrix_message_id": "9002",
            "source_user_id": "123456789",
        }
    ]


@pytest.mark.asyncio
async def test_processor_rejects_multi_attachment_message_with_service_reply():
    store = FakeStore()
    bitrix = FakeBitrixSender()
    telegram = FakeTelegramClient()
    processor = TelegramToBitrixProcessor(
        bitrix_client=bitrix,
        store=store,
        telegram_client=telegram,
    )

    await processor.process_update(
        {
            "update_id": 779,
            "message": {
                "message_id": 57,
                "message_thread_id": 2,
                "chat": {"id": -1001234567890},
                "from": {"id": 123456789, "is_bot": False},
                "caption": "Два файла",
                "document": {"file_id": "tg-file-1", "file_name": "report.pdf"},
                "video": {"file_id": "tg-file-2", "file_name": "clip.mp4"},
            },
        }
    )

    assert telegram.downloaded_file_ids == []
    assert bitrix.sent == []
    assert bitrix.uploaded == []
    assert store.created_links == []
    assert len(telegram.sent_messages) == 1
    chat_id, topic_id, service_text = telegram.sent_messages[0]
    assert chat_id == "-1001234567890"
    assert topic_id == 2
    assert "Несколько вложений" in service_text


@pytest.mark.asyncio
async def test_processor_rejects_media_group_with_single_service_reply():
    store = FakeStore()
    bitrix = FakeBitrixSender()
    telegram = FakeTelegramClient()
    processor = TelegramToBitrixProcessor(
        bitrix_client=bitrix,
        store=store,
        telegram_client=telegram,
    )

    for message_id in (58, 59):
        await processor.process_update(
            {
                "message": {
                    "message_id": message_id,
                    "message_thread_id": 2,
                    "media_group_id": "album-1",
                    "chat": {"id": -1001234567890},
                    "from": {"id": 123456789, "is_bot": False},
                    "document": {"file_id": f"tg-file-{message_id}", "file_name": "file.pdf"},
                },
            }
        )

    assert telegram.downloaded_file_ids == []
    assert bitrix.uploaded == []
    assert store.created_links == []
    assert len(telegram.sent_messages) == 1


@pytest.mark.asyncio
async def test_processor_sends_topic_message_to_mapped_bitrix_dialog_and_stores_link():
    store = FakeStore()
    bitrix = FakeBitrixSender()
    processor = TelegramToBitrixProcessor(bitrix_client=bitrix, store=store)

    await processor.process_update(
        {
            "update_id": 777,
            "message": {
                "message_id": 55,
                "message_thread_id": 2,
                "chat": {"id": -1001234567890},
                "from": {"id": 123456789, "is_bot": False},
                "text": "Ответ из Telegram",
            },
        }
    )

    assert bitrix.sent == [("1924", "Ответ из Telegram")]
    assert store.created_links == [
        {
            "mapping": store.mapping,
            "telegram_message_id": 55,
            "bitrix_message_id": "9001",
            "source_user_id": "123456789",
        }
    ]


@pytest.mark.asyncio
async def test_processor_ignores_already_linked_telegram_message():
    store = FakeStore()
    store.existing_link = SimpleNamespace(bitrix_message_id="old")
    bitrix = FakeBitrixSender()
    processor = TelegramToBitrixProcessor(bitrix_client=bitrix, store=store)

    await processor.process_update(
        {
            "message": {
                "message_id": 55,
                "message_thread_id": 2,
                "chat": {"id": -1001234567890},
                "from": {"id": 123456789, "is_bot": False},
                "text": "Дубль",
            }
        }
    )

    assert bitrix.sent == []
    assert store.created_links == []


@pytest.mark.asyncio
async def test_processor_ignores_bot_messages_and_unmapped_topics():
    store = FakeStore()
    bitrix = FakeBitrixSender()
    processor = TelegramToBitrixProcessor(bitrix_client=bitrix, store=store)

    await processor.process_update(
        {
            "message": {
                "message_id": 56,
                "message_thread_id": 2,
                "chat": {"id": -1001234567890},
                "from": {"id": 1, "is_bot": True},
                "text": "bot echo",
            }
        }
    )
    await processor.process_update(
        {
            "message": {
                "message_id": 57,
                "message_thread_id": 999,
                "chat": {"id": -1001234567890},
                "from": {"id": 123456789, "is_bot": False},
                "text": "unknown topic",
            }
        }
    )

    assert bitrix.sent == []
    assert store.created_links == []


@pytest.mark.asyncio
async def test_processor_updates_linked_bitrix_message_from_telegram_edit():
    store = FakeStore()
    store.existing_link = SimpleNamespace(bitrix_message_id="9001")
    bitrix = FakeBitrixSender()
    processor = TelegramToBitrixProcessor(bitrix_client=bitrix, store=store)

    await processor.process_update(
        {
            "edited_message": {
                "message_id": 55,
                "message_thread_id": 2,
                "chat": {"id": -1001234567890},
                "from": {"id": 123456789, "is_bot": False},
                "text": "Исправленный ответ",
            }
        }
    )

    assert bitrix.sent == []
    assert bitrix.updated == [("9001", "Исправленный ответ")]
    assert store.created_links == []


@pytest.mark.asyncio
async def test_processor_ignores_telegram_edit_without_existing_link():
    store = FakeStore()
    bitrix = FakeBitrixSender()
    processor = TelegramToBitrixProcessor(bitrix_client=bitrix, store=store)

    await processor.process_update(
        {
            "edited_message": {
                "message_id": 999,
                "message_thread_id": 2,
                "chat": {"id": -1001234567890},
                "from": {"id": 123456789, "is_bot": False},
                "text": "Нечего редактировать",
            }
        }
    )

    assert bitrix.sent == []
    assert bitrix.updated == []
    assert store.created_links == []


@pytest.mark.asyncio
async def test_processor_deletes_linked_bitrix_message_when_telegram_edit_contains_del_marker():
    store = FakeStore()
    store.existing_link = SimpleNamespace(bitrix_message_id="9001")
    bitrix = FakeBitrixSender()
    processor = TelegramToBitrixProcessor(bitrix_client=bitrix, store=store)

    await processor.process_update(
        {
            "edited_message": {
                "message_id": 55,
                "message_thread_id": 2,
                "chat": {"id": -1001234567890},
                "from": {"id": 123456789, "is_bot": False},
                "text": "Исходный текст [del]",
            }
        }
    )

    assert bitrix.sent == []
    assert bitrix.updated == []
    assert bitrix.deleted == ["9001"]
    assert store.deleted_link_keys == [("-1001234567890", 55)]
    assert store.existing_link.bitrix_message_id == "9001"
    assert store.existing_link.direction == "telegram_to_bitrix_deleted"
    assert store.created_links == []


@pytest.mark.asyncio
async def test_processor_treats_del_marker_case_insensitively():
    store = FakeStore()
    store.existing_link = SimpleNamespace(bitrix_message_id="9001")
    bitrix = FakeBitrixSender()
    processor = TelegramToBitrixProcessor(bitrix_client=bitrix, store=store)

    await processor.process_update(
        {
            "edited_message": {
                "message_id": 55,
                "message_thread_id": 2,
                "chat": {"id": -1001234567890},
                "from": {"id": 123456789, "is_bot": False},
                "text": "Исходный текст [DEL]",
            }
        }
    )

    assert bitrix.deleted == ["9001"]


@pytest.mark.asyncio
async def test_processor_ignores_later_telegram_edits_after_marker_delete():
    store = FakeStore()
    store.existing_link = SimpleNamespace(
        bitrix_message_id="9001",
        direction="telegram_to_bitrix_deleted",
    )
    bitrix = FakeBitrixSender()
    processor = TelegramToBitrixProcessor(bitrix_client=bitrix, store=store)

    await processor.process_update(
        {
            "edited_message": {
                "message_id": 55,
                "message_thread_id": 2,
                "chat": {"id": -1001234567890},
                "from": {"id": 123456789, "is_bot": False},
                "text": "Исходный текст без маркера",
            }
        }
    )

    assert bitrix.sent == []
    assert bitrix.updated == []
    assert bitrix.deleted == []
