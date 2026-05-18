from app.sync.bitrix_messages import (
    BitrixAttachment,
    BitrixMessageEvent,
    format_bitrix_message_for_telegram,
    format_deleted_bitrix_message_for_telegram,
    parse_bitrix_message_event,
    topic_title_for_bitrix_message,
)

PRIVATE_OUTGOING_EVENT = {
    "type": "ONIMV2MESSAGEADD",
    "eventId": 4,
    "date": "2026-05-16T22:39:06+03:00",
    "data": {
        "chat": {
            "id": 115603,
            "name": "",
            "type": "private",
            "dialogId": "1924",
            "messageType": "P",
        },
        "user": {"id": 1001, "name": "Петров Петр", "firstName": "Петр", "lastName": "Петров"},
        "message": {
            "id": 24177192,
            "chatId": 115603,
            "authorId": 1001,
            "text": "Да, беру в работу",
            "isSystem": False,
        },
    },
}


GROUP_INCOMING_EVENT = {
    "type": "ONIMV2MESSAGEADD",
    "eventId": 5,
    "date": "2026-05-16T22:40:00+03:00",
    "data": {
        "chat": {
            "id": 9290,
            "name": 'Группа: "ERP help desk"',
            "type": "sonetGroup",
            "dialogId": "chat9290",
            "messageType": "C",
        },
        "user": {
            "id": 1221,
            "name": "Дмитрий Пудовкин",
            "firstName": "Дмитрий",
            "lastName": "Пудовкин",
        },
        "message": {
            "id": 24177193,
            "chatId": 9290,
            "authorId": 1221,
            "message": "Посмотрите, пожалуйста",
            "isSystem": False,
        },
    },
}


def test_parse_private_message_event_from_observed_payload():
    message = parse_bitrix_message_event(PRIVATE_OUTGOING_EVENT)

    assert message == BitrixMessageEvent(
        event_id="4",
        event_type="ONIMV2MESSAGEADD",
        message_id="24177192",
        chat_id="115603",
        dialog_id="1924",
        chat_name="",
        chat_type="private",
        message_type="P",
        author_id="1001",
        author_name="Петров Петр",
        text="Да, беру в работу",
        is_private=True,
    )


def test_parse_message_attachments_from_params_file_id_observed_payload():
    event = {
        **GROUP_INCOMING_EVENT,
        "data": {
            **GROUP_INCOMING_EVENT["data"],
            "message": {
                **GROUP_INCOMING_EVENT["data"]["message"],
                "params": {"FILE_ID": ["3461430"]},
            },
        },
    }

    message = parse_bitrix_message_event(event)

    assert message is not None
    assert message.attachments == (
        BitrixAttachment(
            file_id="3461430",
            name="",
            mime_type="",
            download_url="",
            is_image=False,
        ),
    )


def test_parse_message_attachments_from_file_payload():
    event = {
        **PRIVATE_OUTGOING_EVENT,
        "data": {
            **PRIVATE_OUTGOING_EVENT["data"],
            "message": {
                **PRIVATE_OUTGOING_EVENT["data"]["message"],
                "files": [
                    {
                        "id": 321,
                        "name": "screenshot.png",
                        "type": "image/png",
                        "urlDownload": "https://example.invalid/download/321",
                    },
                    {
                        "id": 322,
                        "name": "report.pdf",
                        "type": "application/pdf",
                        "downloadUrl": "https://example.invalid/download/322",
                    },
                ],
            },
        },
    }

    message = parse_bitrix_message_event(event)

    assert message is not None
    assert message.attachments == (
        BitrixAttachment(
            file_id="321",
            name="screenshot.png",
            mime_type="image/png",
            download_url="https://example.invalid/download/321",
            is_image=True,
        ),
        BitrixAttachment(
            file_id="322",
            name="report.pdf",
            mime_type="application/pdf",
            download_url="https://example.invalid/download/322",
            is_image=False,
        ),
    )


def test_parse_allows_attachment_only_message_without_text():
    event = {
        **PRIVATE_OUTGOING_EVENT,
        "data": {
            **PRIVATE_OUTGOING_EVENT["data"],
            "message": {
                "id": 24177192,
                "chatId": 115603,
                "authorId": 1001,
                "files": [
                    {
                        "id": 321,
                        "name": "screenshot.png",
                        "type": "image/png",
                        "urlDownload": "https://example.invalid/download/321",
                    }
                ],
            },
        },
    }

    message = parse_bitrix_message_event(event)

    assert message is not None
    assert message.text == ""
    assert len(message.attachments) == 1


def test_parse_returns_none_for_non_message_event():
    event = {"type": "ONIMV2REACTIONCHANGE", "eventId": 3, "data": {}}

    assert parse_bitrix_message_event(event) is None


def test_private_topic_uses_peer_name_when_known_otherwise_dialog_id():
    message = parse_bitrix_message_event(PRIVATE_OUTGOING_EVENT)

    assert message is not None
    assert (
        topic_title_for_bitrix_message(message, peer_name="Иван Петров")
        == "Иван Петров"
    )
    assert topic_title_for_bitrix_message(message) == "1924"


def test_group_topic_uses_chat_name():
    message = parse_bitrix_message_event(GROUP_INCOMING_EVENT)

    assert message is not None
    assert topic_title_for_bitrix_message(message) == 'Группа: "ERP help desk"'


def test_private_format_includes_names_and_marks_self_messages():
    message = parse_bitrix_message_event(PRIVATE_OUTGOING_EVENT)

    assert message is not None
    assert (
        format_bitrix_message_for_telegram(message, self_user_id="1001")
        == "↗️ Петров Петр: Да, беру в работу"
    )
    assert (
        format_bitrix_message_for_telegram(message, self_user_id="1221")
        == "Петров Петр: Да, беру в работу"
    )


def test_bitrix_url_tags_are_cleaned_to_plain_telegram_links():
    event = {
        **PRIVATE_OUTGOING_EVENT,
        "data": {
            **PRIVATE_OUTGOING_EVENT["data"],
            "message": {
                **PRIVATE_OUTGOING_EVENT["data"]["message"],
                "text": "[URL]https://example.invalid/tasks/354452/[/URL]",
            },
        },
    }

    message = parse_bitrix_message_event(event)

    assert message is not None
    assert message.text == "https://example.invalid/tasks/354452/"
    assert (
        format_bitrix_message_for_telegram(message, self_user_id="1221")
        == "Петров Петр: https://example.invalid/tasks/354452/"
    )


def test_bitrix_labeled_url_tags_preserve_label_and_link():
    event = {
        **PRIVATE_OUTGOING_EVENT,
        "data": {
            **PRIVATE_OUTGOING_EVENT["data"],
            "message": {
                **PRIVATE_OUTGOING_EVENT["data"]["message"],
                "text": "Смотри [URL=https://example.invalid/tasks/354452/]задачу[/URL]",
            },
        },
    }

    message = parse_bitrix_message_event(event)

    assert message is not None
    assert message.text == "Смотри задачу (https://example.invalid/tasks/354452/)"


def test_group_format_includes_names_and_marks_self_messages():
    message = parse_bitrix_message_event(GROUP_INCOMING_EVENT)

    assert message is not None
    assert (
        format_bitrix_message_for_telegram(message, self_user_id="1001")
        == "Пудовкин Дмитрий: Посмотрите, пожалуйста"
    )
    assert (
        format_bitrix_message_for_telegram(message, self_user_id="1221")
        == "↗️ Пудовкин Дмитрий: Посмотрите, пожалуйста"
    )


def test_update_event_reuses_message_parser():
    event = {**PRIVATE_OUTGOING_EVENT, "type": "ONIMV2MESSAGEUPDATE", "eventId": 6}

    message = parse_bitrix_message_event(event)

    assert message is not None
    assert message.is_update
    assert message.message_id == "24177192"


def test_delete_event_can_be_parsed_without_text_or_author():
    event = {
        "type": "ONIMV2MESSAGEDELETE",
        "eventId": 7,
        "data": {
            "chat": {"id": 115603, "type": "private", "dialogId": "1924", "messageType": "P"},
            "message": {"id": 24177192, "chatId": 115603},
        },
    }

    message = parse_bitrix_message_event(event)

    assert message is not None
    assert message.is_delete
    assert message.chat_id == "115603"
    assert message.message_id == "24177192"


def test_deleted_message_format_uses_strikethrough_and_deleted_marker():
    assert (
        format_deleted_bitrix_message_for_telegram("Удаляемый текст")
        == "<s>Удаляемый текст</s>\n\n<i>deleted</i>"
    )
