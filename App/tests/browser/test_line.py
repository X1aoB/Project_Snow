"""Opening a line: how long a key is remembered, a key that is wrong, and one's own Codex subscription."""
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
    sheet.get_by_label("型号").select_option("gpt-synthetic")
    sheet.get_by_role("button", name="就用它").click()
    sheet.wait_for(state="detached")
    assert me.run("return [host.configured(), host.state.provider, host.state.model, host.state.reasoningEffort]") == [True, "codex_subscription", "gpt-synthetic", "low"]
    assert connector.json()["connector_token"] not in me.run("return JSON.stringify([{ ...localStorage }, { ...sessionStorage }])")
