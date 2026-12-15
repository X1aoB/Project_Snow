"""The real browser, activities API and subscription broker, on a loopback fixture."""
from concurrent.futures import ThreadPoolExecutor
import json
import httpx
import pytest

from tests.browser.site import FENNI, LIFU
from tests.browser.test_groups import start_group
from tests.browser.test_preview_feedback import PreviewSite, preview


class ConnectedPreview(PreviewSite):
    @staticmethod
    async def _in_front(request, call_next):
        async def activities(req):
            if req.url.path.startswith("/public/v2/activities/"):
                req.state.local_preview_byok = True
            return await call_next(req)
        return await PreviewSite._in_front(request, activities)


@pytest.fixture(scope="module")
def running_site(tmp_path_factory):
    with ConnectedPreview(tmp_path_factory.mktemp("paired"), subscription_enabled=True).running() as site:
        yield site


def pair(me, site):
    p = preview(me)
    me.run("""host.state.config.features.subscription_activities=true;
        const { openCodex }=await import('/ui/codex.js'); void openCodex(host);""")
    box = p.locator("dialog[open]")
    box.get_by_role("button", name="生成配对码并复制").click()
    code = box.locator(".codes span")
    code.wait_for()
    path = site.origin + "/public/v1/subscription/connector/"

    def send(where, body):
        response = httpx.post(path + where, headers={"Origin": site.origin}, json=body, timeout=8, trust_env=False)
        assert response.status_code == 200
        return response.json()

    auth = send("connect", {"pairing_code": code.inner_text(), "protocol_version": 2, "models": [
        {"id": "gpt-synthetic", "display_name": "模拟订阅", "reasoning_efforts": ["low", "persistent"],
         "default_reasoning_effort": "low"}]})
    box.get_by_label("型号", exact=True).select_option("gpt-synthetic")
    box.get_by_label("推理强度").select_option("persistent")
    box.get_by_role("button", name="就用它").click()
    box.wait_for(state="detached")
    assert me.run("return host.state.provider==='codex_subscription' && host.state.reasoningEffort==='persistent'")

    def return_job(answer):
        ticket = {"connector_token": auth["connector_token"]}
        # The Playwright route which permits only loopback must stay responsive
        # while the per-turn request gets to the real broker.
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(send, "poll", ticket)
            while not result.done():
                p.wait_for_timeout(25)
            job = result.result()["job"]
        assert job["effort"] == "persistent" and job["model"] == "gpt-synthetic"
        assert [row["role"] for row in job["messages"]] == ["system", "user"]
        payload = json.loads(job["messages"][-1]["content"])
        send("result", {**ticket, "job_id": job["job_id"], "content": json.dumps(answer, ensure_ascii=False)})
        return payload
    return p, return_job


def play(p, kind):
    p.locator(".start-games").click()
    box = p.locator("dialog.activity-sheet[open]")
    box.locator(f"[data-kind={kind}]").click()
    box.get_by_text("依次使用订阅额度", exact=False).wait_for()
    box.get_by_role("button", name="在这里开始").click()
    panel = p.locator(".play-chat-controls")
    panel.wait_for()
    return panel


def test_real_pairing_and_two_published_turns_only(visitor, site):
    me = visitor(phone=True)
    p, give = pair(me, site)
    start_group(me, FENNI, LIFU)
    p.locator(".group-composer textarea[aria-label]").first.fill("这份草稿不能交给活动")
    panel = play(p, "truth")
    panel.locator("textarea").fill("合成样例，晴天。")
    panel.get_by_role("button", name="回答", exact=True).click()
    first = give({"text": "第一位的回答。"})
    assert first["published"] == ["合成样例，晴天。"]
    panel.get_by_role("button", name="问里芙").click()
    second = give({"text": "第二位的回答。"})
    assert second["published"] == ["合成样例，晴天。", "第一位的回答。"]
    assert "这份草稿" not in str(first) + str(second)
    panel.get_by_text("已调用 2 次", exact=True).wait_for()
    panel.get_by_role("button", name="结束并继续聊", exact=True).click()
    assert p.locator(".group-composer textarea[aria-label]").first.input_value() == "这份草稿不能交给活动"
    assert not site.spent


def test_anonymous_ballots_run_sequentially_without_leaking_choices(visitor, site):
    me = visitor()
    p, give = pair(me, site)
    start_group(me, FENNI, LIFU)
    panel = play(p, "poll")
    with p.expect_response("**/public/v2/activities/play") as sent:
        panel.locator(".btn.soft").last.click()
        first = give({"choice": 0})
        second = give({"choice": 1})
    assert first["published"] == second["published"] == []
    result = sent.value.json()
    assert len(first["options"]) >= 2 and first["options"] == second["options"]
    assert result["counts"] == [1, 1] + [0] * (len(first["options"]) - 2) and "answers" not in result
    assert result["usage"]["provider_calls"] == 2
    assert "speaker" not in result and "published" not in result
    panel.get_by_role("button", name="公布票数").click()
    panel.get_by_text("已调用 2 次", exact=True).wait_for()
    assert not site.spent
