import asyncio
import logging
from typing import Protocol

logger = logging.getLogger(__name__)


class Poller(Protocol):
    async def poll_once(self) -> dict: ...


async def run_bitrix_polling_loop(
    poller: Poller,
    *,
    interval_seconds: int,
    stop_event: asyncio.Event,
) -> None:
    while not stop_event.is_set():
        try:
            result = await poller.poll_once()
            logger.info("Bitrix polling completed", extra={"bitrix_polling": result})
        except Exception:
            logger.exception("Bitrix polling failed")

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
        except TimeoutError:
            continue
