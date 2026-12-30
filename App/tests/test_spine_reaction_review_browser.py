"""Review controls with synthetic actors, deterministic renderer clocks and a fresh browser."""
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from scripts.serve_spine_reaction_review import review_module


APP = Path(__file__).resolve().parents[1]
PAGE = APP / "public_frontend_src/spine-stage/reaction-review"
ORIGIN = "http://127.0.0.1:8898"
pytestmark = pytest.mark.skipif(os.getenv("RUN_PUBLIC_E2E") != "1", reason="browser regression tier")


def review_fixture():
    """The real page with one synthetic actor and renderers that only record what they were asked to draw."""
    actor = b'{"characterId":"one"}'
    digest = lambda data: hashlib.sha256(data).hexdigest()
    states = ["neutral", "happy", "embarrassed", "angry", "surprised"]
    motions = ["lean_in", "tremble", "recoil", "startle"]
    index = json.dumps({
        "candidate": "mo.01", "schema": "snow.spine.reactions/1",
        "motions": motions, "expressions": states,
        "characters": {"one": {"name": "合成角色", "bytes": len(actor), "sha256": digest(actor), "path": "actors/one.json"}},
        "rules": {motion: {state: {"standard": "surprised", "soft": None} for state in states} for motion in motions},
    }).encode()
    fixtures = {
        "/review-package.json": ("application/json", json.dumps({"packageSha256": digest(index)})),
        "/candidate/index.json": ("application/json", index),
        "/candidate/actors/one.json": ("application/json", actor),
        "/legacy/motions.json": ("application/json", json.dumps({"one": {"motions": {m: {} for m in motions}}})),
        "/spine-stage/spine-webgl-3.8.95.mjs": ("text/javascript", "export default {};"),
        "/modules/character-stage/approved-source.mjs": ("text/javascript", """
            export function createApprovedSource() {return {loadAssets:async()=>({}),dispose(){}}}
        """),
        "/modules/character-stage/webgl.mjs": ("text/javascript", """
            export async function createWebGLRenderer({canvas,reviewMotions,reviewReaction}) {
              canvas.dataset.mode = reviewReaction ? 'new' : reviewMotions ? 'bones' : 'flat';
              return {
                async prepareReview(){await window.pendingReview;},
                draw(dt, snap) {
                  const {expressionState, stageMotion}=snap.characters[0];
                  if (reviewReaction) (window.drawn ||= []).push([expressionState, stageMotion, snap.reviewTime, performance.now()]);
                  canvas.dataset.clock=String(snap.reviewTime);
                  canvas.dataset.variant=snap.characters[0].reactionVariant;
                },
                dispose(){}
              };
            }
        """),
    }

    def route_request(route):
        url = urlsplit(route.request.url)
        assert url.netloc == "127.0.0.1:8898"
        path = url.path
        if path in fixtures:
            mime, data = fixtures[path]
        elif path.startswith("/modules/"):
            module = review_module(path)
            assert module is not None, path
            mime, data = "text/javascript", module.read_bytes()
        else:
            data = (PAGE / (path.lstrip("/") or "index.html")).read_bytes()
            mime = "text/javascript" if path.endswith(".mjs") else "text/css" if path.endswith(".css") else "text/html"
        route.fulfill(status=200, content_type=mime, body=data)

    return index, digest, motions, route_request


def test_stage_modules_do_not_expose_the_native_bridge():
    assert review_module("/modules/native-ios.mjs") == APP / "public_frontend/modules/native-ios.mjs"
    assert review_module("/modules/ios-bridge.mjs") is None
    assert review_module("/modules/character-stage/../ios-bridge.mjs") is None


def test_three_clocks_freeze_while_preparing_and_decisions_survive_reload():
    from playwright.sync_api import sync_playwright

    index, digest, _, route_request = review_fixture()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("PROJECT_SNOW_PLAYWRIGHT_CHANNEL") or None)
        try:
            page = browser.new_page()
            page.route("**/*", route_request)
            page.goto(ORIGIN)
            ready = page.locator('main[data-ready="true"]')
            ready.wait_for()
            modes = page.locator("canvas").evaluate_all("(cs)=>cs.map(c=>c.dataset.mode)")
            assert modes == ["flat", "bones", "new"]
            page.locator("#seek").evaluate("e=>{e.value=6;e.dispatchEvent(new Event('input'))}")
            assert page.locator("canvas").evaluate_all("(cs)=>cs.map(c=>c.dataset.clock)") == ["0.2"] * 3
            page.click("#back")
            assert "第 5 帧" in page.locator("#clock").inner_text()
            page.click("#forward")
            page.evaluate("window.pendingReview=new Promise(r=>window.releaseReview=r); void 0")
            page.select_option("#variant", "soft")
            assert page.locator("#approve").is_disabled()
            page.evaluate("window.releaseReview()")
            ready.wait_for()
            assert page.locator("canvas").evaluate_all("(cs)=>cs.map(c=>c.dataset.variant)") == ["soft"] * 3
            assert "第 6 帧" in page.locator("#clock").inner_text()
            page.fill("#note", "峰值自然")
            page.click("#approve")
            page.reload()
            ready.wait_for()
            page.select_option("#variant", "soft")
            ready.wait_for()
            assert page.locator("#note").input_value() == "峰值自然"
            assert page.locator("#approve").get_attribute("aria-pressed") == "true"
            with page.expect_download() as download:
                page.click("#export")
            receipt = json.loads(download.value.path().read_bytes())
            assert receipt["packageSha256"] == digest(index)
            assert len(receipt["decisions"]) == 1
            assert receipt["decisions"][0]["variant"] == "soft"
            page.select_option("#expression", "surprised")
            ready.wait_for()
            assert page.locator("#scope").input_value() == "all"
            assert page.locator("#approve").get_attribute("aria-pressed") == "false"
        finally:
            browser.close()


def test_reactions_play_in_a_row_at_full_speed_and_the_rest_can_be_approved_together():
    from playwright.sync_api import sync_playwright

    _, _, motions, route_request = review_fixture()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("PROJECT_SNOW_PLAYWRIGHT_CHANNEL") or None)
        try:
            page = browser.new_page()
            page.route("**/*", route_request)
            page.goto(ORIGIN)
            page.locator('main[data-ready="true"]').wait_for()
            page.click("#tour")
            page.wait_for_function("document.querySelector('#playing').textContent.includes('靠近')")
            page.locator('#tour[aria-pressed="false"]').wait_for(timeout=20_000)
            drawn = page.evaluate("window.drawn")
            order = [motion for i, (_, motion, *_) in enumerate(drawn) if i == 0 or drawn[i - 1][1] != motion]
            assert order == motions and {row[0] for row in drawn} == {"neutral"}
            for motion in motions:
                clip = [row for row in drawn if row[1] == motion]
                start = max(i for i, row in enumerate(clip) if row[2] == 0)
                assert clip[-1][2] == 1.2 and 1100 < clip[-1][3] - clip[start][3] < 1800

            page.check("#onward")
            page.click("#tour")
            page.wait_for_function("document.querySelector('#playing').textContent.includes('开心')", timeout=20_000)
            page.keyboard.press("2")  # something looked wrong: stop here and write it down
            assert page.locator("#tour").get_attribute("aria-pressed") == "false"
            page.keyboard.type("12 看一下手")
            assert page.locator("#note").input_value() == "12 看一下手"
            assert page.locator("#expression").input_value() == "happy"

            page.click("#approve-motion")
            assert "已审 4 项" in page.locator("#progress").inner_text()
            page.click("#approve-actor")
            assert "已审 16 项" in page.locator("#progress").inner_text()
            assert page.locator("#approve-actor").is_disabled() and page.locator("#approve-rest").is_disabled()
            with page.expect_download() as download:
                page.click("#export")
            rows = json.loads(download.value.path().read_bytes())["decisions"]
            assert [row["note"] for row in rows if row["decision"] == "needs_revision"] == ["12 看一下手"]
            assert sum(row.get("batch", False) for row in rows) == 15
            page.click("#undo")  # only the last batch
            assert "已审 4 项" in page.locator("#progress").inner_text()
            page.locator("body").click(position={"x": 2, "y": 2})
            page.keyboard.press("ArrowRight")
            page.locator('main[data-ready="true"]').wait_for()
            page.keyboard.press("1")
            assert "已审 5 项" in page.locator("#progress").inner_text()
        finally:
            browser.close()
