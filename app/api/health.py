from fastapi import APIRouter, Response, status

from app.config import settings
from app.db.session import check_database

router = APIRouter(tags=["health"])

REQUIRED_PRODUCTION_SETTINGS = {
    "TELEGRAM_BOT_TOKEN": "telegram_bot_token",
    "TELEGRAM_GROUP_ID": "telegram_group_id",
    "TELEGRAM_WEBHOOK_SECRET": "telegram_webhook_secret",
    "BITRIX_REST_BASE_URL": "bitrix_rest_base_url",
}


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
async def ready(response: Response) -> dict[str, object]:
    if settings.app_env != "production":
        return {"status": "ok", "checks": {"app": "ok"}}

    missing = [
        env_name
        for env_name, setting_name in REQUIRED_PRODUCTION_SETTINGS.items()
        if not str(getattr(settings, setting_name)).strip()
    ]
    if missing:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {
            "status": "not_ready",
            "checks": {
                "app": "ok",
                "config": {"status": "missing", "missing": missing},
            },
        }

    try:
        await check_database()
    except Exception:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {
            "status": "not_ready",
            "checks": {
                "app": "ok",
                "config": {"status": "ok"},
                "database": {"status": "unavailable"},
            },
        }

    return {
        "status": "ok",
        "checks": {"app": "ok", "config": {"status": "ok"}, "database": {"status": "ok"}},
    }
