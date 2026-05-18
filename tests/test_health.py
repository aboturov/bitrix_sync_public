from fastapi.testclient import TestClient

from app.main import app


def test_health_returns_ok():
    client = TestClient(app)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_returns_ok_for_development_skeleton():
    import app.api.health as health_module

    health_module.settings.app_env = "development"
    client = TestClient(app)

    response = client.get("/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "checks": {"app": "ok"}}


def test_ready_rejects_production_when_required_config_is_missing():
    import app.api.health as health_module

    health_module.settings.app_env = "production"
    health_module.settings.telegram_bot_token = ""
    health_module.settings.telegram_group_id = "-100123"
    health_module.settings.telegram_webhook_secret = "secret"
    health_module.settings.bitrix_rest_base_url = "https://example.bitrix24.ru/rest/1/token/"
    client = TestClient(app)

    response = client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "checks": {
            "app": "ok",
            "config": {
                "status": "missing",
                "missing": ["TELEGRAM_BOT_TOKEN"],
            },
        },
    }


def test_ready_accepts_production_when_required_config_and_database_are_present():
    import app.api.health as health_module

    async def fake_check_database() -> None:
        return None

    health_module.check_database = fake_check_database
    health_module.settings.app_env = "production"
    health_module.settings.telegram_bot_token = "bot-token"
    health_module.settings.telegram_group_id = "-100123"
    health_module.settings.telegram_webhook_secret = "secret"
    health_module.settings.bitrix_rest_base_url = "https://example.bitrix24.ru/rest/1/token/"
    client = TestClient(app)

    response = client.get("/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "checks": {"app": "ok", "config": {"status": "ok"}, "database": {"status": "ok"}},
    }


def test_ready_rejects_production_when_database_is_unavailable():
    import app.api.health as health_module

    async def fake_check_database() -> None:
        raise RuntimeError("database unavailable")

    health_module.check_database = fake_check_database
    health_module.settings.app_env = "production"
    health_module.settings.telegram_bot_token = "bot-token"
    health_module.settings.telegram_group_id = "-100123"
    health_module.settings.telegram_webhook_secret = "secret"
    health_module.settings.bitrix_rest_base_url = "https://example.bitrix24.ru/rest/1/token/"
    client = TestClient(app)

    response = client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "checks": {
            "app": "ok",
            "config": {"status": "ok"},
            "database": {"status": "unavailable"},
        },
    }
