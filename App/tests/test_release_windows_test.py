"""Only the explicit unsigned 2.1.0 preview can serve this synthetic NSIS fixture."""
import json
import sys
from hashlib import sha256
from types import SimpleNamespace

import pytest

from ops import owner_access, release_access, smoke_audience
from ops.release_access import WINDOWS_TEST_210, Audience, WindowsTest210
from ops.windows_test_210 import verify_windows_test_210
from tests.test_owner_deployment import APP, FIXTURE, SAMPLE, gateway, request
from tests.test_release_access import NOINDEX, STALE, VALID, fetch, no_shared_caching, resealed

FILE = "Xiaoji-2.1.0-win32-x64-unsigned.exe"
ROUTE = "/downloads/desktop/test/" + FILE
HEADER = "X-Snow-Windows-Test"
EXE_TYPE = "application/vnd.microsoft.portable-executable"


def fixture_pe(*, signed=False, pe64=False):
    # Non-executable data with the same header fields checked by verify-win.cjs.
    header = bytearray(4096)
    header[:2] = b"MZ"
    header[60] = 128
    header[128:132] = b"PE\0\0"
    header[148] = 240 if pe64 else 224
    header[152:154] = b"\x0b\x02" if pe64 else b"\x0b\x01"
    offset = 152 + (112 if pe64 else 96)
    header[offset - 4] = 16
    if signed:
        header[offset + 32] = 1
    return bytes(header) + b"synthetic test data"


def check(artifact, receipt, **changes):
    pins = dict(sha256=sha256(artifact.read_bytes()).hexdigest(), size=artifact.stat().st_size,
                receipt_sha256=sha256(receipt.read_bytes()).hexdigest())
    return verify_windows_test_210(artifact, receipt, **{**pins, **changes})


@pytest.fixture
def sample(tmp_path, monkeypatch):
    monkeypatch.setattr(owner_access, "STICKER_DIGEST", sha256(FIXTURE).hexdigest())
    artifact = tmp_path / "private" / ROUTE[1:]
    artifact.parent.mkdir(parents=True)
    receipt = tmp_path / "receipt.json"
    return artifact, receipt


def prepare(sample, body=None, **changes):
    artifact, receipt = sample
    payload = fixture_pe() if body is None else body
    data = {"unsigned": True, "installer": FILE, "bytes": len(payload), "sha256": sha256(payload).hexdigest(),
            "launch": {"version": "2.1.0", "status": "ok", "platform": "win32", "arch": "x64",
                       "offline": True, "packaged": True}}
    data["launch"].update(changes.pop("launch", {}))
    data.update(changes)
    artifact.write_bytes(payload)
    receipt.write_bytes(json.dumps(data).encode())
    return check(artifact, receipt)


def render(audience, pin=None, **kwargs):
    return release_access.render(APP / "infra", FIXTURE, SAMPLE, audience=audience, windows_test_210=pin,
                                 **{"formal": True, "installers_210": True, **kwargs})


def test_independent_pins_unsigned_state_and_native_receipt_are_required(sample):
    assert WINDOWS_TEST_210 == ROUTE
    pin = prepare(sample)
    assert pin == WindowsTest210(sha256(fixture_pe()).hexdigest(), len(fixture_pe()))
    assert prepare(sample, fixture_pe(pe64=True)).size == pin.size
    for body in (b"not an installer", fixture_pe()[:160], fixture_pe(signed=True),
                 fixture_pe(pe64=True, signed=True)):
        with pytest.raises(ValueError):
            prepare(sample, body)
    for bad in ({"unsigned": False}, {"unsigned": 1}, {"installer": "other.exe"},
                {"sha256": "b" * 64}, {"bytes": 12}, {"launch": {"version": "2.0.0"}},
                {"launch": {"status": "unknown"}}, {"launch": {"offline": 1}},
                {"launch": {"packaged": False}}, {"launch": {"platform": "darwin"}},
                {"launch": {"arch": "arm64"}}):
        with pytest.raises(ValueError, match="receipt"):
            prepare(sample, **bad)
    prepare(sample)
    for override in ({"size": 1}, {"size": True}, {"size": 1536 * 1024**2 + 1},
                     {"sha256": "c" * 64}, {"sha256": "a" * 64 + "\n"}, {"receipt_sha256": "d" * 64}):
        with pytest.raises(ValueError):
            check(*sample, **override)
    artifact, receipt = sample
    renamed = artifact.with_name("renamed.exe")
    renamed.write_bytes(artifact.read_bytes())
    with pytest.raises(ValueError, match="name"):
        check(renamed, receipt)
    artifact.with_name("link.exe").hardlink_to(artifact)
    with pytest.raises(ValueError, match="regular"):
        check(artifact, receipt)


@pytest.mark.parametrize("audience,prior_digest", [
    (Audience.PUBLIC, "041c3dd86afddc7dca9661a47d84d48c886cf99fc95b79e4ac8d145a48429939"),
    (Audience.RESTRICTED, "0511d0dc848258da68faf84dd8c732c2366a8c31d334b79bef2fe52b4b3036a5"),
])
def test_rollback_and_sealed_copy_checks(sample, tmp_path, monkeypatch, audience, prior_digest):
    pin = prepare(sample)
    before = render(audience)
    assert sha256(before["access.caddy"]).hexdigest() == prior_digest
    for invalid in (False, True, {}, pin.marker):
        with pytest.raises(ValueError):
            render(audience, invalid)
    with pytest.raises(ValueError):
        render(audience, pin, installers_210=False)
    selected = render(audience, pin)
    assert smoke_audience.identify(selected) == audience.value
    for wrong in (b"2.0.0 win32-x64 unsigned", b"2.1.0 win32-x64 signed"):
        changed = selected["access.caddy"].replace(b"2.1.0 win32-x64 unsigned", wrong)
        with pytest.raises(ValueError, match="Unrecognized"):
            smoke_audience.identify(resealed(selected, "access.caddy", changed))
    owner = tmp_path / "owner"
    (owner / "page").mkdir(parents=True)
    routing = SimpleNamespace(owner_overlay=lambda *_: owner / "overlay.json")
    monkeypatch.setitem(sys.modules, "routing", routing)
    for name, raw in selected.items():
        (owner / name).write_bytes(raw)
    assert smoke_audience.selected(tmp_path, tmp_path) == audience.value
    sample[0].write_bytes(fixture_pe()[:-1] + b"!")
    with pytest.raises(ValueError, match="digest"):
        smoke_audience.selected(tmp_path, tmp_path)
    for name, raw in before.items():
        (owner / name).write_bytes(raw)
    assert smoke_audience.selected(tmp_path, tmp_path) == audience.value


def test_default_gateway_denies_the_test_file_even_if_already_staged(sample, tmp_path):
    prepare(sample)
    with gateway(tmp_path, rendered=render(Audience.PUBLIC)) as (port, calls):
        calls.clear()
        for cookie in ("", STALE, VALID):
            for method in ("GET", "HEAD"):
                status, headers, body = fetch(port, ROUTE, cookie, method)
                assert status == 404 and not body and not headers[HEADER]
                no_shared_caching(headers)
        assert not calls


@pytest.mark.parametrize("audience", list(Audience))
def test_exact_unsigned_route_only_in_opted_in_channel(sample, tmp_path, audience):
    pin = prepare(sample)
    with gateway(tmp_path, rendered=render(audience, pin)) as (port, calls):
        calls.clear()
        for cookie in ("", STALE, VALID):
            for method in ("GET", "HEAD"):
                status, headers, body = fetch(port, ROUTE, cookie, method, Range="bytes=0-1")
                no_shared_caching(headers)
                assert headers.get_all("X-Robots-Tag") == NOINDEX
                if audience is Audience.RESTRICTED and cookie != VALID:
                    assert status == 503 and not headers[HEADER] and fixture_pe() not in body
                    continue
                assert status == 200 and body == (fixture_pe() if method == "GET" else b"")
                assert headers.get_all(HEADER) == [f"2.1.0 win32-x64 unsigned {pin.size} {pin.sha256}"]
                assert headers.get_all("Content-Disposition") == [f"attachment; filename={FILE}"]
                assert headers["Content-Type"] == EXE_TYPE and headers["X-Content-Type-Options"] == "nosniff"
                assert headers["Content-Length"] == str(pin.size) and not headers["Content-Encoding"]
                assert headers["Accept-Ranges"] == "none" and not headers["Content-Range"]
        assert request(port, ROUTE, VALID, "POST")[0] == 405
        for unknown in (ROUTE + "?", ROUTE + "?token=1", ROUTE + ".part", ROUTE.lower(),
                        ROUTE.replace("/test/", "/"), ROUTE.replace("/test/", "/test/./"),
                        ROUTE.replace("/test/", "/%74est/"), ROUTE.replace("2.1.0", "2.1.1"),
                        ROUTE.replace("exe", "dmg"), "/downloads/desktop/win32/x64/current.json"):
            status, headers, body = fetch(port, unknown, VALID)
            assert status == 404 and not headers[HEADER] and not body
        for path in release_access.INSTALLERS_210:
            target = tmp_path / "private" / path[1:]
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_bytes(b"formal")
            status, headers, body = fetch(port, path, VALID)
            assert status == 200 and body == b"formal" and not headers[HEADER]
        sample[0].write_bytes(b"size changed")
        assert not fetch(port, ROUTE, VALID, "HEAD")[1][HEADER]
        sample[0].unlink()
        status, headers, _ = fetch(port, ROUTE, VALID)
        assert status == 404 and not headers[HEADER]
        assert not calls
