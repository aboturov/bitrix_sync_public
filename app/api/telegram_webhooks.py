import secrets
from typing import Any

from fastapi import APIRouter, Header, HTTPException, status

from app.bitrix.client import BitrixClient
from app.config import settings
from app.sync.telegram_events import TelegramEventStore, TelegramToBitrixProcessor
from app.telegram.client import TelegramClient

router = APIRouter(prefix="/webhooks", tags=["telegram-webhooks"])
telegram_event_store = TelegramEventStore()
telegram_to_bitrix_processor = (
    TelegramToBitrixProcessor(
        bitrix_client=BitrixClient(settings.bitrix_rest_base_url),
        store=telegram_event_store,
        telegram_client=TelegramClient(settings.telegram_bot_token)
        if settings.telegram_bot_token
        else None,
    )
    if settings.bitrix_rest_base_url
    else None
)


@router.post("/telegram")
async def telegram_webhook(
    update: dict[str, Any],
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
) -> dict[str, str]:
    if not settings.telegram_webhook_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Telegram webhook secret is not configured",
        )

    if x_telegram_bot_api_secret_token is None or not secrets.compare_digest(
        x_telegram_bot_api_secret_token,
        settings.telegram_webhook_secret,
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid Telegram webhook secret",
        )

    try:
        await telegram_event_store.record_telegram_update(update)
        if telegram_to_bitrix_processor is not None:
            await telegram_to_bitrix_processor.process_update(update)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Telegram update was not persisted",
        ) from exc

    return {"status": "accepted"}
