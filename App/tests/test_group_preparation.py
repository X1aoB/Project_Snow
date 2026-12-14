"""The generation event loop stays available while role-specific rules load."""
import asyncio
from threading import Event, get_ident

from tests.group_fixtures import Harness, envelope


def test_heartbeat_runs_during_speaker_preparation():
    async def check():
        harness = Harness()
        data = envelope()["chat"]
        current = asyncio.get_running_loop()
        entered = asyncio.Event()
        release = Event()
        thread_ids = []
        main_thread = get_ident()

        def rules(cid, request, docs):
            thread_ids.append(get_ident())
            current.call_soon_threadsafe(entered.set)
            assert release.wait(timeout=1), "independent heartbeat was blocked by rule preparation"
            return {}, {}

        async def heartbeat():
            await entered.wait()
            await asyncio.sleep(0)
            release.set()

        harness.sources.speaker_rules = rules
        prepared = harness.service.prepare(data, "chat", "synthetic")
        try:
            await asyncio.gather(heartbeat(), harness.service.context(data, prepared))
            assert len(thread_ids) == len(prepared["candidates"])
            assert main_thread not in thread_ids
        finally:
            release.set()
            await harness.close()
    asyncio.run(check())
