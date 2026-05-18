from app.main import _telegram_group_chat_id


def test_telegram_group_chat_id_adds_supergroup_prefix_for_internal_id():
    assert _telegram_group_chat_id("1234567890") == "-1001234567890"


def test_telegram_group_chat_id_preserves_negative_chat_id():
    assert _telegram_group_chat_id("-1001234567890") == "-1001234567890"
