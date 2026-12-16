"""Opening a line: how long a key is remembered, a key that is wrong, and one's own Codex subscription."""
import os
from pathlib import Path
import shutil
import subprocess
import threading

import httpx
import pytest

from tests.browser.site import KEY, LIFU, Site

WHERE = "const key = 'project-snow-public:byok'; return [Boolean(localStorage.getItem(key)), Boolean(sessionStorage.getItem(key))];"


@pytest.fixture(scope="module")
def running_site(tmp_path_factory):
    with Site(tmp_path_factory.mktemp("site"), subscription_enabled=True).running() as site:
        yield site


def test_a_key_is_remembered_for_a_week_or_only_until_the_page_closes(visitor):
    for week in (True, False):
        me = visitor()
        me.run("void host.openConnect();")
        sheet = me.page.locator("dialog[open]")
        sheet.locator("input[type=password]").fill(KEY)
        sheet.get_by_label("记住 7 天").set_checked(week)
        sheet.get_by_role("button", name="接通", exact=True).click()
        sheet.wait_for(state="detached")
        assert me.run(WHERE) == [week, not week]
        hours = me.run("return (host.state.credentialExpiresAt - Date.now()) / 3600000")
        assert 167 < hours <= 168 if week else 11 < hours <= 12
        again = me.open()
        assert me.run("return host.configured()", page=again) is week


def test_a_wrong_key_says_so_and_keeps_nothing(visitor, site):
    me = visitor(expected=("/public/v1/byok/",))
    me.run("void host.openConnect();")
    sheet = me.page.locator("dialog[open]")
    real, site.app.state.provider_http._for_current_loop = site.app.state.provider_http._for_current_loop, refused
    try:
        sheet.locator("input[type=password]").fill("sk-somebody-typed-this-wrong")
        sheet.get_by_role("button", name="接通", exact=True).click()
        sheet.locator(".error", has_text="这个 Key 没有通过").wait_for()
    finally:
        site.app.state.provider_http._for_current_loop = real
    assert me.run(WHERE) == [False, False] and not me.run("return host.configured()") and site.spent == []


async def refused():
    return httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(401, json={"error": {"message": "invalid key"}})))


def test_ones_own_codex_subscription_can_be_paired_and_used(visitor, site):
    me = visitor()
    me.run("const { openCodex } = await import('/ui/codex.js'); void openCodex(host);")
    sheet = me.page.locator("dialog[open]")
    sheet.get_by_role("button", name="生成配对码").click()
    code = sheet.locator(".codes span")
    code.wait_for()
    connector = httpx.post(f"{site.origin}/public/v1/subscription/connector/connect", headers={"Origin": site.origin}, json={
        "pairing_code": code.inner_text(), "protocol_version": 2,
        "models": [{"id": "gpt-synthetic", "display_name": "合成型号", "reasoning_efforts": ["low", "high"], "default_reasoning_effort": "low"}]})
    assert connector.status_code == 200
    sheet.get_by_label("型号", exact=True).select_option("gpt-synthetic")
    sheet.get_by_role("button", name="就用它").click()
    sheet.wait_for(state="detached")
    assert me.run("return [host.configured(), host.state.provider, host.state.model, host.state.reasoningEffort]") == [True, "codex_subscription", "gpt-synthetic", "low"]
    assert connector.json()["connector_token"] not in me.run("return JSON.stringify([{ ...localStorage }, { ...sessionStorage }])")


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node.js")
def test_browser_to_real_connector_through_offline_app_server(visitor, site):
    # Native Node fetch, a real loopback server and a fake CLI. No desktop
    # clipboard, login files, production entry or model traffic.
    me = visitor()
    me.page.evaluate("Object.defineProperty(navigator, 'clipboard', {value: {writeText: async () => {}}})")
    me.run("void host.openConnect()")
    me.page.get_by_role("button", name="用 Codex 订阅连接").click()
    sheet = me.page.locator("dialog[open]")
    sheet.get_by_role("button", name="生成配对码并复制").click()
    code = sheet.locator(".codes span")
    code.wait_for()
    root = Path(__file__).resolve().parents[2]
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(
        ("NODE_", "OPENAI_", "CODEX_", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "SSLKEYLOGFILE"))}
    proc = subprocess.Popen([shutil.which("node"), str(root / "public_frontend/downloads/snow-codex-connector.mjs"),
                             "--allow-local", "--site", site.origin, "--codex",
                             str(root / "tests/fixtures/subscription_app_server.mjs")],
                            env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    # Do not close a pipe before the CLI has even finished its version, config,
    # account and model checks. Measure browser pairing from the actual prompt.
    ready = threading.Event()

    def read_prompt():
        marker = "配对码：".encode()
        tail = b""
        while chunk := proc.stdout.read1(1024):
            if marker in tail + chunk:
                ready.set()
            tail = (tail + chunk)[-len(marker):]

    reader = threading.Thread(target=read_prompt, daemon=True)
    reader.start()
    try:
        assert ready.wait(timeout=30), "offline connector never prompted for pairing"
        proc.stdin.write((code.inner_text() + "\n").encode("ascii"))
        proc.stdin.close()
        sheet.get_by_label("型号", exact=True).wait_for(timeout=12000)
        assert sheet.get_by_label("型号", exact=True).input_value() == "gpt-6.3-astra"
        assert sheet.get_by_label("推理强度").input_value() == "persistent"
        sheet.get_by_role("button", name="断开", exact=True).click()
        sheet.get_by_role("button", name="生成配对码并复制").wait_for()
        # An explicit revocation stops the connector, even while long-polling.
        assert proc.wait(timeout=8) == 1
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        proc.stdin.close()
        reader.join(timeout=2)
        proc.stdout.close()


def test_subscription_shortcut_handles_clipboard_denial_and_opt_in_reconnect(visitor, site):
    me = visitor(phone=True)
    me.page.evaluate("""() => {
      const writeText = async value => {
        if (!window.allowFixture) throw Error('blocked');
        window.copiedFixture = value;
      };
      Object.defineProperty(navigator, 'clipboard', {value: {writeText}});
    }""")
    me.run("void host.openConnect()")
    me.page.get_by_role("button", name="用 Codex 订阅连接").click()
    sheet = me.page.locator("dialog[open]")
    sheet.get_by_role("button", name="生成配对码并复制").click()
    sheet.get_by_text("浏览器未允许自动复制", exact=False).wait_for()
    code = sheet.locator(".codes span")
    assert me.page.evaluate("getSelection().toString().length") == 43
    me.page.evaluate("window.allowFixture = true")
    sheet.get_by_role("button", name="复制配对码", exact=True).click()
    sheet.get_by_text("配对码已复制", exact=False).wait_for()
    assert me.page.evaluate("window.copiedFixture") == code.inner_text()
    assert sheet.evaluate("dialog => dialog.scrollWidth <= dialog.clientWidth + 1")

    def pair():
        res = httpx.post(f"{site.origin}/public/v1/subscription/connector/connect",
                         headers={"Origin": site.origin}, json={
            "pairing_code": code.inner_text(), "protocol_version": 2,
            "models": [{"id": "gpt-6.3-astra", "display_name": "合成型号",
                        "reasoning_efforts": ["high", "persistent"], "default_reasoning_effort": "high"}]})
        assert res.status_code == 200

    pair()
    sheet.get_by_label("推理强度").select_option("persistent")
    sheet.get_by_role("button", name="就用它").click()
    sheet.wait_for(state="detached")
    me.run("const {openCodex} = await import('/ui/codex.js'); void openCodex(host);")
    sheet.get_by_role("button", name="断开", exact=True).click()
    again = sheet.get_by_label("配对后直接使用", exact=False)
    assert not again.is_checked()
    again.check()
    # Some browsers keep the permission prompt open. The connector must
    # still see the code and the tab must still finish the same handshake.
    me.page.evaluate("() => {navigator.clipboard.writeText=()=>new Promise(()=>{});}")
    sheet.get_by_role("button", name="生成配对码并复制").click()
    code.wait_for()
    check = sheet.get_by_role("button", name="检查配对状态")
    assert check.is_enabled()
    pair()
    check.click()
    sheet.wait_for(state="detached", timeout=8000)
    assert me.run("return [host.configured(), host.state.model, host.state.reasoningEffort]") == [
        True, "gpt-6.3-astra", "persistent"]
