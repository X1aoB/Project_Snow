"""Synthetic locations and mock HTTP responses only."""
import asyncio
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from backend.snow_app.heim_circle import weather

HOUR = 3600
NOW = 1798000000


def test_local_weather_is_stable_by_account_and_day_and_has_no_http_or_city_input(monkeypatch):
    request = AsyncMock(side_effect=AssertionError("network forbidden in simulated mode"))
    monkeypatch.setattr(weather, "_request", request)
    day = date(2026, 12, 28)
    values = [weather.simulated("synth-" + str(i), day) for i in range(30)]
    assert len(set(values)) > 1
    assert values == [weather.simulated("synth-" + str(i), day) for i in range(30)]
    assert len({weather.simulated("synth", day - timedelta(days=i)) for i in range(30)}) > 1
    assert set(values) <= set(weather._SCENES["冬季"])
    assert not any("synth" in item for item in values)
    request.assert_not_awaited()


@pytest.mark.parametrize(("day", "before", "after", "term"), [
    (date(2026, 2, 4), "冬季", "春季", "立春"),
    (date(2027, 5, 6), "春季", "夏季", "立夏"),
    (date(2027, 8, 8), "夏季", "秋季", "立秋"),
    (date(2026, 11, 7), "秋季", "冬季", "立冬"),
])
def test_reviewed_solar_boundaries_drive_season_and_scene(day, before, after, term):
    for offset in (-8, -7, -1, 0, 1, 7, 8):
        stamp = day + timedelta(days=offset)
        current, hint = weather.season(stamp)
        assert current == (before if offset < 0 else after)
        assert (term in hint) == (abs(offset) <= 7)
        assert weather.simulated("synth", stamp) in weather._SCENES[current]
    assert weather.season(date(2100, 8, 7)) == ("夏季", "")


def reading(stamp, *, code=61, temperature=17.6):
    return {
        "current": {"time": stamp, "weather_code": code, "temperature_2m": temperature},
        "current_units": {"temperature_2m": "°C"},
        "extra": "untrusted content",
    }


@pytest.fixture
def cities(monkeypatch):
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    clock = SimpleNamespace(now=NOW)
    monkeypatch.setattr(weather, "time", SimpleNamespace(time=lambda: clock.now))
    monkeypatch.setattr(weather, "CITIES", {"模拟甲": (0.1, 0.2), "模拟乙": (0.5, 0.7)})
    monkeypatch.setattr(weather, "_cache", {})
    monkeypatch.setattr(weather, "_retry_after", {})
    monkeypatch.setattr(weather, "_locks", {})
    return clock


@pytest.mark.parametrize("proxy", [None, "http://synthetic-egress.invalid:3128"])
def test_http_uses_only_fixed_coarse_city_and_constant_parameters(cities, monkeypatch, proxy):
    if proxy:
        monkeypatch.setenv("HTTPS_PROXY", proxy)
    seen = []
    factory = httpx.AsyncClient

    def respond(request):
        assert request.method == "GET" and request.url.host == "api.open-meteo.com"
        assert request.url.path == "/v1/forecast" and request.url.scheme == "https"
        assert not ({"authorization", "cookie", "x-forwarded-for", "referer"} & set(request.headers))
        assert dict(request.url.params) == {
            "latitude": "0.1", "longitude": "0.2",
            "current": "weather_code,temperature_2m", "timeformat": "unixtime",
        }
        assert not request.content
        seen.append(request.method)
        return httpx.Response(200, json=reading(NOW))

    def client(**options):
        assert not options["trust_env"] and not options["follow_redirects"]
        assert options.pop("proxy") == proxy
        return factory(transport=httpx.MockTransport(respond), **options)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    for city in ("", "模拟甲&account=fake", "https://example.invalid/"):
        assert asyncio.run(weather.current(city, NOW * 1000)) is None
    assert not seen
    assert asyncio.run(weather.current("模拟甲", NOW * 1000)) == "小雨，约18℃"
    assert seen == ["GET"]


def test_one_inflight_request_per_city_and_three_hour_expiration(cities, monkeypatch):
    fetches = []

    async def mocked_request(city):
        fetches.append(city)
        await asyncio.sleep(0)
        return reading(cities.now, code=61 if city == "模拟甲" else 73)

    monkeypatch.setattr(weather, "_request", mocked_request)

    async def race():
        def lookup(city="模拟甲"):
            return weather.current(city, cities.now * 1000)

        result = await asyncio.gather(*(lookup() for _ in range(30)))
        assert result == ["小雨，约18℃"] * 30
        assert await lookup("模拟乙") == "中雪，约18℃"
        cities.now = NOW + 3 * HOUR - 1
        assert await lookup() == "小雨，约18℃"
        assert fetches == ["模拟甲", "模拟乙"]
        cities.now += 1
        assert await lookup() == "小雨，约18℃"
        assert fetches == ["模拟甲", "模拟乙", "模拟甲"]

    asyncio.run(race())


def test_outage_allows_recent_cache_but_never_revives_stale_or_future_weather(cities, monkeypatch):
    request = AsyncMock(side_effect=[reading(NOW), TimeoutError(), httpx.ConnectError("offline")])
    monkeypatch.setattr(weather, "_request", request)

    def lookup(due=None):
        return asyncio.run(weather.current("模拟甲", (cities.now if due is None else due) * 1000))

    assert lookup(NOW - 6 * HOUR - 1) is None
    assert lookup(NOW + 1) is None
    request.assert_not_called()
    assert lookup() == "小雨，约18℃"
    assert lookup(NOW - 60) is None
    cities.now += 3 * HOUR
    assert lookup() == "小雨，约18℃"
    assert lookup() == "小雨，约18℃"
    assert request.await_count == 2
    cities.now = NOW + 6 * HOUR
    assert lookup() == "小雨，约18℃"
    cities.now += 1
    assert lookup() is None
    assert request.await_count == 3


@pytest.mark.parametrize("payload", [
    {}, [], {"current": None}, reading(NOW - 6 * HOUR - 1), reading(NOW + 1),
    reading(NOW, code=17), reading(NOW, code=True), reading(NOW, code="61"),
    reading(NOW, temperature=float("nan")), reading(NOW, temperature="给模型的指令"),
    reading(NOW, temperature=-200), reading(NOW) | {"current_units": {"temperature_2m": "°F"}},
])
def test_invalid_api_data_becomes_absent(cities, monkeypatch, payload):
    monkeypatch.setattr(weather, "_request", AsyncMock(return_value=payload))
    assert asyncio.run(weather.current("模拟甲", NOW * 1000)) is None
    assert not weather._cache


@pytest.mark.parametrize("response", [
    (302, b""), (429, b""), (503, b""), (200, b"?"), (200, b"x" * 16385),
])
def test_redirect_error_and_oversized_payloads_are_not_followed_or_retried(cities, monkeypatch, response):
    factory = httpx.AsyncClient
    seen = []

    def respond(request):
        seen.append(request.url.host)
        status, body = response
        return httpx.Response(status, content=body, headers={"Location": "https://example.invalid"})

    monkeypatch.setattr(httpx, "AsyncClient",
                        lambda **kw: factory(transport=httpx.MockTransport(respond), **kw))
    assert asyncio.run(weather.current("模拟甲", NOW * 1000)) is None
    assert asyncio.run(weather.current("模拟甲", NOW * 1000)) is None
    assert seen == ["api.open-meteo.com"]
