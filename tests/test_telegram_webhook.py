from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app


class FakeTelegramEventStore:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.recorded_updates: list[dict[str, object]] = []

    async def record_telegram_update(self, update: dict[str, object]) -> None:
        if self.fail:
            raise RuntimeError("database unavailable")
        self.recorded_updates.append(update)


def _client_with_webhook_secret(secret: str = "valid_secret_123") -> TestClient:
    get_settings.cache_clear()
    import app.api.telegram_webhooks as telegram_webhooks_module
    import app.config as config_module

    config_module.settings.telegram_webhook_secret = secret
    telegram_webhooks_module.settings.telegram_webhook_secret = secret
    return TestClient(app)


def test_telegram_webhook_rejects_missing_secret_header():
    client = _client_with_webhook_secret()

    response = client.post("/webhooks/telegram", json={"update_id": 123})

    assert response.status_code == 403


def test_telegram_webhook_rejects_wrong_secret_header():
    client = _client_with_webhook_secret()

    response = client.post(
        "/webhooks/telegram",
        headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"},
        json={"update_id": 123},
    )

    assert response.status_code == 403


def test_telegram_webhook_records_update_before_accepting():
    import app.api.telegram_webhooks as telegram_webhooks_module

    store = FakeTelegramEventStore()
    telegram_webhooks_module.telegram_event_store = store
    client = _client_with_webhook_secret()

    response = client.post(
        "/webhooks/telegram",
        headers={"X-Telegram-Bot-Api-Secret-Token": "valid_secret_123"},
        json={"update_id": 123},
    )

    assert response.status_code == 200
    assert response.json() == {"status": "accepted"}
    assert store.recorded_updates == [{"update_id": 123}]


def test_telegram_webhook_rejects_update_when_database_is_unavailable():
    import app.api.telegram_webhooks as telegram_webhooks_module

    telegram_webhooks_module.telegram_event_store = FakeTelegramEventStore(fail=True)
    client = _client_with_webhook_secret()

    response = client.post(
        "/webhooks/telegram",
        headers={"X-Telegram-Bot-Api-Secret-Token": "valid_secret_123"},
        json={"update_id": 123},
    )

    assert response.status_code == 503
    assert response.json() == {"detail": "Telegram update was not persisted"}
