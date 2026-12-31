"""Upgrade receipts and the actual settings panel, without a connected model."""
import json
from pathlib import Path

import pytest

from tests.browser.site import Site
from tests.browser.test_pages import PROBLEMS


CATALOG = Path(__file__).resolve().parents[2] / "public_frontend" / "announcements.json"
READ = "project-snow-public:announcements:read:v1"
RELEASE = "snow-2-1-0-release"
CARD = "#home-surface .today-card.update"


@pytest.fixture(scope="module")
def running_site(tmp_path_factory):
    # Exercise the public 2.1 feature set. The generic site can also run in the
    # older review mode, where promising direct publication would be incorrect.
    with Site(tmp_path_factory.mktemp("formal"), heim_circle_v1=True, heim_auto_v1=True, weather_v1=True,
              world_circle_v1=True, world_direct_v1=True, world_review_v1=False, world_filter_path=None,
              image_input_v1=True, image_check_v1=True).running() as active:
        yield active


@pytest.mark.parametrize("width", [320, 390, 820, 1280])
def test_formal_notice_is_independent_and_persists_across_upgrade(visitor, site, width):
    me = visitor(phone=width < 820, viewport={"width": width, "height": 840})
    page = me.page
    me.scene_settled()
    me.run("host.localPreferences.setItem(value, JSON.stringify(['update:2026-12-19-snow-2-0-0-inbox:2026-12-19T03:09:32+08:00']))", READ)
    page.route("**/public/v1/build-info*", lambda route: route.fulfill(
        json={"app_version": "2.1.0", "revision": "12345678" * 5}))
    page.reload()
    me.started()
    page.locator(CARD).click()
    page.get_by_role("heading", name="更新了什么").wait_for()
    notes = page.locator(".pbody details.release-note")
    assert notes.evaluate_all("nodes => nodes.map(node => node.open)") == [True, False, False, False]
    assert "2.1.0 · 基地里的新鲜事" in notes.first.inner_text()
    assert "海姆圈" in notes.first.inner_text() and "世界圈" in notes.first.inner_text()
    assert "发张图 · " in notes.first.inner_text() and "互动与天气 · " in notes.first.inner_text()
    assert "节日与生日 · " in notes.first.inner_text() and "星祈节" in notes.first.inner_text()
    assert "给她挑个声音" not in page.locator(".pbody").text_content()
    assert "百炼" not in notes.first.inner_text()
    assert page.locator(".pbody .sr").filter(has_text="版本").locator("small").inner_text() == "2.1.0"
    assert "12345678" not in page.locator(".pbody").text_content()
    assert not me.run(PROBLEMS)
    archive = page.get_by_role("heading", name="过往更新").locator("..")
    archive.locator("summary").first.click()
    assert "22 位角色" in archive.inner_text()
    archive.locator("summary").nth(1).click()
    assert "消息气泡" in archive.inner_text()
    assert not me.run(PROBLEMS)
    assert me.run("return JSON.parse(host.localPreferences.getItem(value))", READ).count(
        "update:snow-2-1-0-release:2026-12-31T11:30:00+08:00") == 1
    page.goto(site.origin + "/#home")
    page.reload()
    me.started()
    me.until("return host.state.birthdayCalendar?.length === 22")
    assert not me.run("return !!host.state.update")
    assert page.locator(CARD).count() == 0
    me.run("host.go('page', 'about')")
    archive.wait_for()
    assert notes.evaluate_all("nodes => nodes.map(node => node.open)") == [True, False, False, False]
    assert not site.spent


def test_early_exit_does_not_acknowledge_a_late_panel(visitor, site):
    me = visitor(phone=True)
    me.scene_settled()
    page, held = me.page, []
    page.locator(CARD).wait_for()
    # The page reads the build once by itself. That request must not take the place of the one below.
    me.until("return performance.getEntriesByType('resource').some(item => item.name.includes('/public/v1/build-info'))")
    page.route("**/public/v1/build-info*", lambda route: held.append(route), times=1)
    try:
        with page.expect_request("**/public/v1/build-info*"):
            page.locator(CARD).click()
        me.until("return document.querySelector('.pbody .loader')?.offsetHeight > 20")  # Seen, not only present.
        assert len(held) == 1
        me.run("host.go('home')")
        page.locator(CARD).wait_for()
    finally:
        for route in held:
            route.fulfill(json={"app_version": "2.1.0"})
    page.wait_for_load_state("networkidle")
    assert me.run("return host.state.update?.id") == RELEASE
    assert not me.run("return host.localPreferences.getItem(value)", READ)
    page.locator(CARD).click()
    page.locator(".pbody details.release-note[open]").wait_for()
    assert me.run("return host.state.update === null")
    assert not site.spent


def test_older_cached_feed_and_next_semantic_version(visitor, site):
    me = visitor()
    p = me.page
    me.scene_settled()
    p.locator(CARD).click()
    p.locator(".pbody details.release-note[open]").wait_for()
    payload = json.loads(CATALOG.read_text(encoding="utf-8"))
    notice = payload["updates"][0]
    payload["updates"].extend([
        dict(notice, id="snow-2-1-1", version="2.1.1", published_at="2026-12-30T15:31:00+08:00",
             title="2.1.1 · 后续示例"),
        {"id": "archive", "title": "1.4.1：旧公告", "items": ["历史记录"], "published_at": "2026-11-01T01:00:00Z"},
        dict(notice, id="future", published_at="2099-12-31T10:00:00Z", title="尚未发布"),
    ])
    p.route("**/announcements.json", lambda route: route.fulfill(json=payload))
    p.goto(site.origin + "/#home")
    p.reload()
    me.started()
    p.locator(CARD).click()
    current = p.locator(".pbody details.release-note[open]")
    current.wait_for()
    assert "2.1.1 · 后续示例" in current.inner_text()
    body = p.locator(".pbody").text_content()
    assert "旧公告" not in body and "尚未发布" not in body
    assert "2.0.0 · 小吉终端正式发布" in body
    assert not site.spent
