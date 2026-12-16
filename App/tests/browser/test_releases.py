"""What a visitor wrote with one release opens in the next, and again after going back. Also: the pages as they are built."""
import io
import re
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

from scripts.fingerprint_public_frontend import fingerprint
from tests.browser.site import KEY, LIFU

APP = Path(__file__).resolve().parents[2]
RELEASED = "a75b14340637808919795238b31ea90030521929"  # 1.4.1
PARTS = ("public_frontend", "frontend/shared", "frontend/assets/immersive")
SAVED = """const database = await new Promise((done, fail) => { const request = indexedDB.open('project-snow-public'); request.onsuccess = () => done(request.result); request.onerror = () => fail(request.error); });
const rows = await new Promise(done => { const request = database.transaction('messages').objectStore('messages').getAll(); request.onsuccess = () => done(request.result); }), version = database.version;
database.close();
return [version, rows.filter(item => item.characterId === value && item.status === 'sent').sort((a, b) => a.createdAt - b.createdAt).map(item => item.contentBlocks.map(block => block.text).join(' '))];"""


@pytest.fixture(scope="module")
def released(tmp_path_factory):
    folder = tmp_path_factory.mktemp("released")
    archive = subprocess.run(["git", "archive", RELEASED, *(f"App/{part}" for part in PARTS)], cwd=APP.parent, check=True, capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as files:
        files.extractall(folder, filter="data")
    return folder / "App"


@pytest.fixture
def pages(site):
    yield site.serve
    site.serve(APP)


def read(page, person):
    return page.evaluate("async value => {" + SAVED + "}", person)


def say_in_1_4_1(page, text):
    page.locator("#message-input").fill(text)
    page.locator("#send-message").click()
    page.locator("#timeline").get_by_text(f"我听见了：{text}").first.wait_for()


def test_records_go_from_1_4_1_to_this_release_and_back(visitor, pages, released):
    me = visitor()
    me.page.close()
    pages(released)
    old = me.context.new_page()
    old.add_init_script("localStorage.setItem('project-snow-public:onboarding', 'complete')")
    old.goto(me.site.origin)
    old.locator("#accept-experience-notice").click()
    news = old.locator("#announcements-dialog")
    old.add_locator_handler(news, lambda: old.evaluate("document.querySelector('#announcements-dialog').close()"))
    old.locator("#character-list").get_by_text("里芙", exact=True).first.click()
    old.locator("#open-settings").click()
    old.locator('[data-provider-option="deepseek"]').first.click()
    old.locator("#api-key").fill(KEY)
    if not old.locator("#model-id").is_visible():
        old.locator("#toggle-advanced-model").click()
    old.locator("#model-id").fill("deepseek-chat")
    old.locator("#save-model").click()
    old.locator("#settings-dialog").wait_for(state="hidden")
    say_in_1_4_1(old, "这是旧版说的")
    old.locator("#message-input").fill("旧版没发出去的草稿")
    old.wait_for_timeout(600)

    pages(APP)
    old.goto("about:blank")
    old.goto(f"{me.site.origin}/#home")
    me.started(old)
    me.run("await host.openCharacter(value)", LIFU, page=old)
    assert old.locator("#message-input").input_value() == "旧版没发出去的草稿" and me.run("return host.configured()", page=old)
    me.say("这是新版说的", page=old)
    old.locator("#timeline").get_by_text("我听见了：这是新版说的").wait_for()
    me.until("return !host.busy()", page=old)
    both = ["这是旧版说的", "我听见了：这是旧版说的", "这是新版说的", "我听见了：这是新版说的"]
    assert read(old, LIFU) == [4, both]

    pages(released)
    old.goto("about:blank")
    old.goto(me.site.origin)
    old.locator("#timeline").get_by_text("我听见了：这是新版说的").first.wait_for()
    say_in_1_4_1(old, "又回到旧版")
    old.wait_for_timeout(400)
    assert read(old, LIFU) == [4, [*both, "又回到旧版", "我听见了：又回到旧版"]]


def test_the_built_pages_name_every_script_after_its_content(visitor, pages, tmp_path):
    for part in PARTS:
        shutil.copytree(APP / part, tmp_path / part)
    assets = fingerprint(tmp_path)["assets"]
    pages(tmp_path)
    # The reload right after opening can cut off the question where she is: asked afresh (410) or still in progress (409).
    me = visitor(expected=("410 /public/v2/scene/action", "409 /public/v2/scene/action"))
    loaded = []
    me.page.on("request", lambda request: loaded.append(re.sub(r"^https?://[^/]+|\?.*$", "", request.url)))
    me.page.reload()
    me.started()
    # async bootstrap and main script must share one module graph even after
    # fingerprinting. A second URL turns the warm-up into duplicate downloads.
    for resource in ("/modules/first-screen.mjs", "/app.js", "/ui/groups.css"):
        assert loaded.count(assets[resource]) == 1
    for resource in ("/public/v1/config", "/public/v1/characters"):
        assert loaded.count(resource) == 1
    me.run("await host.openCharacter(value)", LIFU)
    me.connect()
    me.say("打包以后也能说话")
    me.page.locator("#timeline").get_by_text("我听见了：打包以后也能说话").wait_for()
    for name in ("account", "line", "chat", "view", "voice", "usage", "favorites", "about"):
        me.run("host.go('page', value); await wait(250);", name)
        assert me.page.locator(".pbody h1").inner_text()
    code = [name for name in loaded if re.search(r"\.(m?js|css)$", name) and not name.startswith("/statistics/")]
    assert len(code) > 25 and [name for name in code if not re.search(r"\.[0-9a-f]{16}\.(m?js|css)$", name)] == []
