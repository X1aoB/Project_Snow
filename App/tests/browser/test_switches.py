"""The site as it will really be switched on: everything that is offered works, and nothing speaks of what is not offered."""
import os
import re
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from backend.snow_app.config import PublicSettings
from tests.browser.site import LIFU, MIYA, Site
from tests.browser.test_groups import say, settled, start_group
from tests.browser.test_pages import PAGES, PROBLEMS, SHEETS

APP = Path(__file__).resolve().parents[2]
VOICE = "语音|声音|充值|额度|账目|听她说"
TEXT = """return [...document.querySelectorAll('body *')].filter(node => node.checkVisibility({ visibilityProperty: true }) && !node.closest('[inert]'))
  .map(node => [...[...node.childNodes].filter(item => item.nodeType === 3).map(item => item.data.trim()), node.getAttribute('aria-label'), node.title, node.placeholder].filter(Boolean).join(' ')).filter(Boolean).join('\\n');"""


def switched_on(version):
    """What the release file says, read by the application's own rules. Without the moving portraits, which need their files."""
    values = dict(line.split("=", 1) for line in (APP / f"ops/candidate-flags/{version}.env").read_text(encoding="utf-8").splitlines() if line)
    with patch.dict(os.environ, {**values, "PYTHON_DOTENV_DISABLED": "1"}, clear=True):
        release = PublicSettings.from_environment()
    names = [name for name in PublicSettings.__dataclass_fields__ if name.endswith(("_v1", "_v2", "_enabled")) or name in {"group_features", "ui_snow_adv"}]
    return {name: getattr(release, name) for name in names if name != "spine_stage_v1"}


@pytest.fixture(scope="module", params=["release file", "opposite account setting"])
def running_site(request, tmp_path_factory):
    switches = switched_on("2.0.0")
    assert not any(switches[name] for name in ("voice_v1", "voice_survey_v1")) and switches["group_chat_v1"]
    if request.param == "opposite account setting":
        enabled = not switches["accounts_v1"]
        switches.update(accounts_v1=enabled, cloud_records_v1=enabled)
    # The published image does not contain these folders, so nothing may need them while paid voices are off.
    left_out = [line.strip("/").replace("/", ".") for line in (APP / ".dockerignore").read_text(encoding="utf-8").splitlines() if line.startswith("/backend/")]
    assert len(left_out) == 2
    absent = {name: None for name in [*sys.modules, *(f"{folder}.{part}" for folder in left_out for part in ("proofs", "routes"))] if name.startswith(tuple(left_out))}
    with patch.dict(sys.modules, absent), Site(tmp_path_factory.mktemp("switches"), **switches).running() as site:
        site.absent = re.compile(VOICE if switches["accounts_v1"] else f"{VOICE}|登录|登陆|注册|账号|云端|恢复码")
        yield site


@pytest.mark.parametrize("phone", [False, True], ids=["computer", "phone"])
def test_only_what_is_offered_is_mentioned_and_it_works(visitor, site, phone):
    me, shown, problems = visitor(phone=phone), {}, {}
    accounts = me.run("return host.state.config.accounts?.enabled === true")

    def look(name):
        me.page.wait_for_timeout(250)
        shown[name], problems[name] = me.run(TEXT), me.run(PROBLEMS)
    look("home before")
    me.run("const { openWelcome } = await import('/ui/connect.js'); void openWelcome(host);")
    look("welcome")
    me.run("document.querySelectorAll('dialog[open]').forEach(item => item.close());")
    me.run("await host.openCharacter(value)", LIFU)
    me.connect()
    me.say("你好")
    me.page.locator("#timeline").get_by_text("我听见了：你好").wait_for()
    look("chat")
    me.page.locator("#chat-more").click()
    look("menu")
    me.page.keyboard.press("Escape")
    for name in (*PAGES, *(["me"] if phone else [])):
        me.run("host.go('page', value);", name)
        me.page.locator(".pbody h1").wait_for()
        look(name)
    me.run("await host.openCharacter(value)", LIFU)
    for name, code in SHEETS.items():
        if name in {"sign in", "terms"}:  # The terms are written for everything that may come.
            continue
        me.run(code)
        me.page.wait_for_timeout(250)
        if name == "connect":
            me.page.locator("dialog[open] [aria-expanded=false]").last.click()
        look(name)
        me.run("document.querySelectorAll('dialog[open]').forEach(item => item.close()); host.closeDrawers(); await wait(120);")
    if accounts:
        me.run(SHEETS["sign in"])
        look("sign in")
        me.run("document.querySelectorAll('dialog[open]').forEach(item => item.close());")
    me.run("await host.visitCharacter(value)", LIFU)
    look("stage")
    start_group(me, LIFU, MIYA)
    say(me, "大家好")
    assert len(settled(me, 1)) > 1
    look("group")
    me.run("host.go('home');")
    look("home")
    me.page.goto(f"{site.origin}/privacy/")
    me.page.locator("#provider-privacy-links a").first.wait_for()
    shown["privacy"] = me.page.evaluate("() => {" + TEXT + "}")

    assert all(len(text) > 40 for text in shown.values()), {name: len(text) for name, text in shown.items()}
    found = {name: sorted({line for line in text.split("\n") if site.absent.search(line)}) for name, text in shown.items()}
    if accounts:  # There the documents to agree to are printed in full.
        found.pop("privacy")
    assert {name: lines for name, lines in found.items() if lines} == {}
    assert {name: lines for name, lines in problems.items() if lines} == {}
