import pytest

from app.sync.bitrix_events import extract_bitrix_event_key, extract_bitrix_offset
from app.sync.bitrix_messages import format_bitrix_message_for_telegram, parse_bitrix_message_event
from app.sync.bitrix_poller import BitrixPoller


class FakeStore:
    def __init__(self) -> None:
        self.offset: str | None = None
        self.recorded_events: list[dict] = []
        self.saved_offsets: list[str] = []
        self.fail_on_event_index: int | None = None

    async def get_offset(self) -> str | None:
        return self.offset

    async def record_bitrix_event(self, event: dict) -> None:
        if self.fail_on_event_index == len(self.recorded_events):
            raise RuntimeError("database unavailable")
        self.recorded_events.append(event)

    async def save_offset(self, offset: str) -> None:
        self.offset = offset
        self.saved_offsets.append(offset)

    async def find_original_text(
        self,
        *,
        bitrix_chat_id: str,
        bitrix_message_id: str,
        self_user_id: str = "",
    ) -> str | None:
        for event in reversed(self.recorded_events):
            message = parse_bitrix_message_event(event)
            if message is None or message.is_delete or not message.text:
                continue
            if message.chat_id == bitrix_chat_id and message.message_id == bitrix_message_id:
                return format_bitrix_message_for_telegram(
                    message,
                    self_user_id=self_user_id,
                )
        return None


class FakeClient:
    def __init__(self, events: list[dict]) -> None:
        self.events = events
        self.subscribed = False
        self.requested_offsets: list[str | None] = []

    async def im_event_subscribe(self) -> dict:
        self.subscribed = True
        return {"ok": True}

    async def im_event_get(self, *, offset: str | None = None) -> list[dict]:
        self.requested_offsets.append(offset)
        return self.events


class FakeMessageProcessor:
    def __init__(self) -> None:
        self.forwarded: list = []
        self.edited: list[tuple[str, str | None]] = []

    async def forward_new_message(self, message) -> None:
        self.forwarded.append(message)

    async def edit_existing_message(
        self,
        message,
        *,
        text: str,
        parse_mode: str | None = None,
    ) -> None:
        self.edited.append((text, parse_mode))


@pytest.mark.parametrize(
    ("event", "expected"),
    [
        ({"type": "ONIMV2REACTIONCHANGE", "eventId": 3}, "event:ONIMV2REACTIONCHANGE:3"),
        ({"id": "evt-1"}, "id:evt-1"),
        ({"ID": "evt-2"}, "id:evt-2"),
        ({"eventName": "ONIMV2MESSAGEADD", "message": {"id": 55}}, "message:ONIMV2MESSAGEADD:55"),
        ({"event": "ONIMV2JOINCHAT", "chat": {"id": "chat7"}}, "payload:"),
    ],
)
def test_extract_bitrix_event_key_prefers_stable_ids(event: dict, expected: str):
    key = extract_bitrix_event_key(event)

    assert key.startswith(expected)


@pytest.mark.parametrize(
    ("event", "expected"),
    [
        ({"eventId": 13}, "13"),
        ({"offset": "11"}, "11"),
        ({"OFFSET": 12}, "12"),
        ({"params": {"offset": "13"}}, "13"),
        ({"id": "no-offset"}, None),
    ],
)
def test_extract_bitrix_offset_handles_known_shapes(event: dict, expected: str | None):
    assert extract_bitrix_offset(event) == expected


@pytest.mark.asyncio
async def test_poller_records_events_then_saves_latest_offset():
    store = FakeStore()
    store.offset = "10"
    client = FakeClient(
        [
            {"type": "ONIMV2REACTIONCHANGE", "eventId": 11},
            {"type": "ONIMV2MESSAGEADD", "eventId": 12},
        ]
    )
    poller = BitrixPoller(client=client, store=store)

    result = await poller.poll_once()

    assert result == {"fetched": 2, "recorded": 2, "offset": "12"}
    assert client.subscribed is True
    assert client.requested_offsets == ["10"]
    assert store.recorded_events == [
        {"type": "ONIMV2REACTIONCHANGE", "eventId": 11},
        {"type": "ONIMV2MESSAGEADD", "eventId": 12},
    ]
    assert store.saved_offsets == ["12"]


@pytest.mark.asyncio
async def test_poller_does_not_save_offset_when_event_persistence_fails():
    store = FakeStore()
    store.offset = "10"
    store.fail_on_event_index = 1
    client = FakeClient(
        [
            {"id": "evt-1", "offset": "11"},
            {"id": "evt-2", "offset": "12"},
        ]
    )
    poller = BitrixPoller(client=client, store=store)

    with pytest.raises(RuntimeError, match="database unavailable"):
        await poller.poll_once()

    assert store.recorded_events == [{"id": "evt-1", "offset": "11"}]
    assert store.saved_offsets == []


@pytest.mark.asyncio
async def test_poller_forwards_add_and_edits_update_delete_before_saving_offset():
    add_event = {
        "type": "ONIMV2MESSAGEADD",
        "eventId": 12,
        "data": {
            "chat": {"id": 1, "type": "private", "dialogId": "2", "messageType": "P"},
            "user": {"id": 1001, "name": "Петр"},
            "message": {"id": 100, "chatId": 1, "authorId": 1001, "text": "Привет"},
        },
    }
    update_event = {
        **add_event,
        "type": "ONIMV2MESSAGEUPDATE",
        "eventId": 13,
        "data": {
            **add_event["data"],
            "message": {"id": 100, "chatId": 1, "authorId": 1001, "text": "Привет 2"},
        },
    }
    delete_event = {
        "type": "ONIMV2MESSAGEDELETE",
        "eventId": 14,
        "data": {
            "chat": {"id": 1, "type": "private", "dialogId": "2", "messageType": "P"},
            "message": {"id": 100, "chatId": 1},
        },
    }
    store = FakeStore()
    processor = FakeMessageProcessor()
    poller = BitrixPoller(
        client=FakeClient([add_event, update_event, delete_event]),
        store=store,
        message_processor=processor,
        self_user_id="1001",
    )

    result = await poller.poll_once()

    assert result["offset"] == "14"
    assert len(processor.forwarded) == 1
    assert processor.edited == [
        ("↗️ Петр: Привет 2", None),
        ("<s>↗️ Петр: Привет 2</s>\n\n<i>deleted</i>", "HTML"),
    ]
    assert store.saved_offsets == ["14"]


@pytest.mark.asyncio
async def test_update_with_added_attachment_appends_file_note():
    update_event = {
        "type": "ONIMV2MESSAGEUPDATE",
        "eventId": 15,
        "data": {
            "chat": {"id": 1, "type": "private", "dialogId": "2", "messageType": "P"},
            "user": {"id": 1002, "name": "Петр"},
            "message": {
                "id": 100,
                "chatId": 1,
                "authorId": 1002,
                "text": "Привет 2",
                "params": {"FILE_ID": ["321", "322"]},
            },
        },
    }
    store = FakeStore()
    processor = FakeMessageProcessor()
    poller = BitrixPoller(
        client=FakeClient([update_event]),
        store=store,
        message_processor=processor,
    )

    result = await poller.poll_once()

    assert result["offset"] == "15"
    assert processor.edited == [("Петр: Привет 2\n\n📎 2 файла", None)]
    assert store.saved_offsets == ["15"]


@pytest.mark.asyncio
async def test_attachment_only_update_uses_file_note_as_non_empty_text():
    update_event = {
        "type": "ONIMV2MESSAGEUPDATE",
        "eventId": 16,
        "data": {
            "chat": {"id": 1, "type": "private", "dialogId": "2", "messageType": "P"},
            "user": {"id": 1002, "name": "Петр"},
            "message": {
                "id": 100,
                "chatId": 1,
                "authorId": 1002,
                "text": "",
                "params": {"FILE_ID": ["321"]},
            },
        },
    }
    store = FakeStore()
    processor = FakeMessageProcessor()
    poller = BitrixPoller(
        client=FakeClient([update_event]),
        store=store,
        message_processor=processor,
    )

    result = await poller.poll_once()

    assert result["offset"] == "16"
    assert processor.edited == [("Петр:\n\n📎 1 файл", None)]
    assert store.saved_offsets == ["16"]
