import asyncio

import pytest

from app.sync.bitrix_worker import run_bitrix_polling_loop


class FakePoller:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls = 0

    async def poll_once(self) -> dict:
        self.calls += 1
        if self.fail:
            raise RuntimeError("boom")
        return {"fetched": 0, "recorded": 0, "offset": None}


@pytest.mark.asyncio
async def test_bitrix_polling_loop_runs_until_stop_event_is_set():
    poller = FakePoller()
    stop_event = asyncio.Event()

    async def stop_soon() -> None:
        await asyncio.sleep(0.01)
        stop_event.set()

    await asyncio.gather(
        run_bitrix_polling_loop(poller, interval_seconds=60, stop_event=stop_event),
        stop_soon(),
    )

    assert poller.calls == 1


@pytest.mark.asyncio
async def test_bitrix_polling_loop_retries_after_poll_failure():
    poller = FakePoller(fail=True)
    stop_event = asyncio.Event()

    async def stop_soon() -> None:
        await asyncio.sleep(0.01)
        stop_event.set()

    await asyncio.gather(
        run_bitrix_polling_loop(poller, interval_seconds=60, stop_event=stop_event),
        stop_soon(),
    )

    assert poller.calls == 1
