from app.telegram.client import (
    TelegramClientError,
    is_message_not_modified_error,
    is_no_text_to_edit_error,
)


def test_detects_message_not_modified_errors():
    error = TelegramClientError(
        'Telegram Bot API HTTP 400: {"description":"Bad Request: message is not modified"}'
    )

    assert is_message_not_modified_error(error) is True


def test_ignores_other_telegram_errors():
    error = TelegramClientError("Bad Request: chat not found")

    assert is_message_not_modified_error(error) is False


def test_detects_no_text_to_edit_errors():
    error = TelegramClientError(
        "Telegram Bot API HTTP 400: "
        '{"description":"Bad Request: there is no text in the message to edit"}'
    )

    assert is_no_text_to_edit_error(error) is True
