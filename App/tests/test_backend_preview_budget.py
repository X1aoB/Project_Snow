from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import httpx

from scripts.serve_backend_preview import LIMIT, ReviewBudget, ReviewClock


def test_review_clock_injects_only_the_group_midnight():
    from datetime import timedelta
    clock = ReviewClock()
    clock.phase = "before"
    before = clock.now()
    clock.phase = "after"
    after = clock.now()
    assert after.date() - before.date() == timedelta(days=1)
    assert after - before == timedelta(minutes=2)


def test_physical_attempt_cap_is_atomic_and_survives_restart(tmp_path):
    path = tmp_path / "synthetic.sqlite3"
    budget = ReviewBudget(path)
    req = httpx.Request("POST", "https://model.invalid/v1/chat/completions")
    def attempt(_):
        try:
            budget.check(req)
        except httpx.RequestError:
            return False
        return True
    budget.check(httpx.Request("GET", "https://model.invalid/v1/models"))
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(attempt, range(41))) == LIMIT
    assert ReviewBudget(path).used() == LIMIT
    assert not attempt(None)


def test_sync_and_async_transports_reserve_before_even_an_unknown_result(tmp_path):
    import asyncio
    budget = ReviewBudget(tmp_path / "budget")
    def fail(*unused):
        raise httpx.ReadTimeout("synthetic")
    async def afail(*unused):
        fail()
    async def go(url):
        async with httpx.AsyncClient(trust_env=False) as client:
            await client.post(url)
    url = "https://no-network.invalid/chat/completions"
    with patch.object(httpx.HTTPTransport, "handle_request", fail), patch.object(httpx.AsyncHTTPTransport, "handle_async_request", afail), budget.enforce():
        for invoke in (lambda: httpx.post(url), lambda: asyncio.run(go(url))):
            try:
                invoke()
            except httpx.ReadTimeout:
                pass
    assert budget.used() == 2
