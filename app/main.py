import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.health import router as health_router
from app.api.telegram_webhooks import router as telegram_webhooks_router
from app.bitrix.client import BitrixClient
from app.config import settings
from app.db.session import init_db
from app.sync.bitrix_events import BitrixEventStore
from app.sync.bitrix_forwarder import BitrixMessageForwarder, BitrixMessageStore
from app.sync.bitrix_poller import BitrixPoller
from app.sync.bitrix_worker import run_bitrix_polling_loop
from app.telegram.client import TelegramClient


def _telegram_group_chat_id(raw_chat_id: str) -> str:
    chat_id = raw_chat_id.strip()
    if chat_id.isdigit():
        return f"-100{chat_id}"
    return chat_id


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    await init_db()
    bitrix_stop_event = asyncio.Event()
    bitrix_polling_task: asyncio.Task | None = None

    if settings.bitrix_rest_base_url:
        bitrix_client = BitrixClient(settings.bitrix_rest_base_url)
        bitrix_event_store = BitrixEventStore()
        message_processor = None
        if (
            settings.telegram_bot_token
            and settings.telegram_group_id
            and settings.bitrix_self_user_id
        ):
            message_processor = BitrixMessageForwarder(
                bitrix_client=bitrix_client,
                telegram_client=TelegramClient(settings.telegram_bot_token),
                store=BitrixMessageStore(),
                telegram_chat_id=_telegram_group_chat_id(settings.telegram_group_id),
                self_user_id=settings.bitrix_self_user_id,
            )
        bitrix_poller = BitrixPoller(
            client=bitrix_client,
            store=bitrix_event_store,
            message_processor=message_processor,
            self_user_id=settings.bitrix_self_user_id,
        )
        bitrix_polling_task = asyncio.create_task(
            run_bitrix_polling_loop(
                bitrix_poller,
                interval_seconds=settings.bitrix_poll_interval_seconds,
                stop_event=bitrix_stop_event,
            )
        )

    try:
        yield
    finally:
        bitrix_stop_event.set()
        if bitrix_polling_task is not None:
            await bitrix_polling_task


app = FastAPI(title=settings.app_name, lifespan=lifespan)
app.include_router(health_router)
app.include_router(telegram_webhooks_router)
