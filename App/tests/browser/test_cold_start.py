"""Startup on a withheld public catalog, without touching user storage or media."""
import hashlib
import json
from urllib.parse import urlsplit

import pytest

from tests.browser.site import NAMES


def descriptor(data: bytes, kind: str):
    digest = hashlib.sha256(data).hexdigest()
    return dict(path=f"objects/{digest}.{kind}", sha256=digest, bytes=len(data))


def catalogue():
    entries = {cid: [dict(id=f"look-{i}", title="测试服装", armor="预览", asset=descriptor(b"{}", "json"),
                          thumbnail=descriptor(b"thumb", "webp"), still=descriptor(b"still", "webp"))]
               for i, cid in enumerate(NAMES.values())}
    raw = json.dumps({"schema": "snow.local-wardrobe/1", "version": "2026.12.16.1",
                      "characters": entries}, ensure_ascii=False).encode()
    return dict(base="/wardrobe/2026.12.16.1/", manifest=descriptor(raw, "json")), raw


@pytest.mark.parametrize("phone,damage", [(True, False), (False, True)])
def test_slow_wardrobe_does_not_lock_home_or_repeat_fetch(visitor, site, phone, damage):
    me = visitor(phone=phone)
    me.scene_settled()
    p = me.page
    outfit, raw = catalogue()
    hits, assets, main = [], [], []
    path = outfit["base"] + outfit["manifest"]["path"]

    def configure(route):
        resp = route.fetch()
        route.fulfill(response=resp, json={**resp.json(), "wardrobe": outfit})

    p.on("request", lambda req: hits.append(urlsplit(req.url).path))
    p.route("**/public/v1/config", configure)
    p.route("**/app.js", lambda route: main.append(route))
    p.route("**" + path, lambda route: assets.append(route))
    p.reload(wait_until="commit")
    me.until("return document.readyState !== 'loading'")
    # The main app is still downloading. Only shared, integrity-checked files
    # may start now, never a session, wardrobe selection or personal data.
    for _ in range(100):
        if assets and main:
            break
        p.wait_for_timeout(25)
    assert len(assets) == len(main) == 1
    assert "/public/v2/account" not in hits and not site.spent
    assert not any(url.endswith(".webp") and url.startswith("/wardrobe/") for url in hits)
    if damage:
        main[0].continue_()
    else:
        notices = []
        p.route("**/announcements.json", lambda route: notices.append(route), times=1)
        with p.expect_request("**/announcements.json"):
            main[0].continue_()
    me.scene_settled()
    assert hits.count("/public/v2/account") == 1
    assert all(hits.count("/public/v1/" + name) == 1 for name in ("config", "characters"))
    assert hits.count("/ui/groups.css") == 1
    assert hits.count("/shared/brand/xiaoji-icon-192.png") == 0
    p.locator(".home-tiles").wait_for()
    button = p.locator(".terminal-links button").filter(has_text="切换皮肤")
    assert "正在加载" in button.inner_text()
    if damage:
        assets[0].fulfill(content_type="application/json", body=b"x" * len(raw))
        button.get_by_text("点此重新加载衣橱").wait_for()
        assert not me.run("return !!host.wardrobe()")
        with p.expect_request("**" + path):
            button.click()
        for _ in range(100):
            if len(assets) > 1:
                break
            p.wait_for_timeout(25)
    else:
        assert len(notices) == 1 and not me.run("return !!host.state.update")
        button.click()
        # A late announcement redraws home while the wardrobe is still loading. The press must survive.
        notices[0].fallback()
        p.locator(".today-card.update").wait_for(state="attached")
        assert button.is_enabled()  # Another button than the one that was pressed.
    assert len(assets) == 1 + int(damage)
    assets[-1].fulfill(content_type="application/json", body=raw)
    p.locator(".outfit-roster").wait_for()
    assert hits.count(path) == 1 + int(damage)
    assert me.run("return host.wardrobe().list(host.state.selected).length") == 1
    assert not site.spent
