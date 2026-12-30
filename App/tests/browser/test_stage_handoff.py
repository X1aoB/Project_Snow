"""A real spotlight, stage and Web Animations with synthetic same-origin art."""
import hashlib
import json
from io import BytesIO

import pytest
from PIL import Image

from tests.browser.site import FENNI, LIFU, NAMES
from tests.browser.test_cold_start import catalogue, descriptor
from tests.browser.test_dialogue_visits import arrivals

EXPRESSIONS = """neutral gentle_smile happy amused teasing relieved serious focused thinking
                 confused skeptical concerned surprised embarrassed sad disappointed annoyed angry""".split()


def poster(height):
    data = BytesIO()
    Image.new("RGBA", (height // 2, height), "#76a9d4").save(data, "WEBP")
    return data.getvalue()


def resource(data, mime):
    return lambda route: route.fulfill(content_type=mime, body=data)


def install_art(me, *, hold=None, broken=False, save=False, network="4g"):
    me.scene_settled()
    page, hits = me.page, []
    # Chromium adapts its network estimate to other traffic on the runner.
    # Explicitly exercise both the high-resolution path and the slow-link fallback.
    connection = json.dumps({"saveData": save, "effectiveType": network})
    page.add_init_script(f"Object.defineProperty(navigator, 'connection', {{value:{connection}}})")
    wardrobe, raw = catalogue()
    catalog = json.loads(raw)
    artwork = {}
    for size, height in (("face", 192), ("portrait", 768), ("thumbnail", 360)):
        data = poster(height)
        record = artwork[size] = descriptor(data, "webp")
        page.route(me.site.origin + wardrobe["base"] + record["path"],
                   resource(data, "image/webp"))
    catalog["previews"] = dict.fromkeys(NAMES.values(), artwork)
    outfit = poster(1440)
    item = catalog["characters"][FENNI][0]
    item.update(still=descriptor(outfit, "webp"), thumbnail=artwork["thumbnail"])
    page.route(me.site.origin + wardrobe["base"] + item["still"]["path"], resource(outfit, "image/webp"))
    raw = json.dumps(catalog).encode()
    wardrobe["manifest"] = descriptor(raw, "json")
    page.route(me.site.origin + wardrobe["base"] + wardrobe["manifest"]["path"],
               lambda route: route.fulfill(content_type="application/json", body=raw))
    full = poster(1024)
    digest = hashlib.sha256(full).hexdigest()

    def image(route):
        hits.append(route.request.url.rsplit("/", 1)[1])
        if hold is not None:
            hold.append(lambda: route.fulfill(content_type="image/webp", body=full))
        else:
            route.fulfill(content_type="image/webp", body=b"bad" if broken else full)

    page.route(me.site.origin + "/synthetic/*.webp", image)

    manifests = {}
    page.route(me.site.origin + "/synthetic/*.json", lambda route: route.fulfill(
        content_type="application/json", body=manifests[route.request.url]))

    def characters(route):
        response = route.fetch()
        roster = response.json()
        for actor in roster["characters"]:
            cid = actor["character_id"]
            path = f"/synthetic/{cid}.json"
            item = dict(face_asset_path="/face.webp", stage_asset_path=f"/synthetic/{cid}.webp",
                        stage_asset_sha256=digest)
            manifest = json.dumps(dict(character_id=cid, expression_state_count=len(EXPRESSIONS),
                                       expressions=dict.fromkeys(EXPRESSIONS, item))).encode()
            actor.update(expression_manifest_url=path,
                         expression_manifest_sha256=hashlib.sha256(manifest).hexdigest())
            manifests[me.site.origin + path] = manifest
        route.fulfill(response=response, json=roster)

    def config(route):
        response = route.fetch()
        body = response.json()
        body["wardrobe"] = wardrobe
        body["group_chat"]["features"]["spine"] = True
        route.fulfill(response=response, json=body)

    page.route(me.site.origin + "/public/v1/config*", config)
    page.route(me.site.origin + "/public/v1/characters*", characters)
    page.reload()
    me.scene_settled()
    me.until("return host.wardrobe() && document.querySelector('.spot-art.drawn img')?.naturalHeight")
    return hits


@pytest.mark.parametrize("phone,dpr,save,broken,network", [
    (True, 3, False, False, "4g"), (True, 3, True, False, "4g"),
    (True, 3, False, True, "4g"), (False, 1, False, False, "4g"),
    (True, 3, False, False, "3g"), (True, 3, False, False, "slow-2g"),
])
def test_spotlight_samples_only_the_featured_actor(visitor, phone, dpr, save, broken, network):
    me = visitor(phone=phone, device_scale_factor=dpr, timezone_id="UTC")
    me.page.clock.set_fixed_time("2026-12-19T11:00:00Z")
    hits = install_art(me, broken=broken, save=save, network=network)
    me.until("return host.state.birthdayCalendar?.length === 22")
    assert me.run("return !host.state.birthdaysToday.length")
    # Resolving the calendar can replace the spotlight. Sample the finished
    # image and its measured height on the same render.
    result = me.until("""const img=document.querySelector('.spot-art.drawn img');
        if (!img?.naturalHeight || !img.getBoundingClientRect().height) return null;
        return [img.closest('.spotlight').dataset.snowCharacter, img.naturalHeight,
                Math.ceil(img.getBoundingClientRect().height * devicePixelRatio)]""")
    cid, height, needed = result
    assert (needed > 768) == phone
    high = phone and not save and network == "4g"
    assert height == (1024 if high and not broken else 768)
    assert set(hits) == ({f"{cid}.webp"} if high else set())
    assert me.run("""return (await host.homePortrait(host.characterById(value), {thumbnail:true}))
                     === host.wardrobe().neutralImage(value,'thumbnail')""", cid)


def test_late_birthday_feed_replaces_only_the_daily_portrait(visitor):
    me = visitor(phone=True, device_scale_factor=3, timezone_id="UTC")
    p = me.page
    me.until("return host.state.birthdayCalendar?.length === 22")
    p.clock.set_fixed_time("2026-12-20T11:00:00Z")
    pending = []
    p.route("**/announcements.json*", lambda route: pending.append(route))
    with p.expect_request("**/announcements.json*"):
        hits = install_art(me)
    hero = p.locator(".spotlight")
    daily = hero.get_attribute("data-snow-character")
    assert hero.locator(".spot-tag").inner_text() == "今天轮到她"
    assert hits == [f"{daily}.webp"]
    assert len(pending) == 1
    pending[0].continue_()
    birthday = NAMES["安卡希雅"]
    assert daily != birthday
    p.locator(f'.spotlight[data-snow-character="{birthday}"] .spot-art.drawn img').wait_for()
    assert hero.locator(".spot-tag").inner_text() == "今天是她的生日"
    assert hero.locator(".spot-art img").evaluate("img => img.naturalHeight") == 1024
    assert hits == [f"{daily}.webp", f"{birthday}.webp"]
    assert not me.site.spent


# Only substitute the GPU and its assets. Exercise the production mount, first
# draw, ownership, status, two DOM layers, real styles and animation cascade.
RENDERER = """
export async function createWebGLRenderer({canvas, assets, onLost}) {
  const ctx = canvas.getContext('2d'), cue = {id: assets[0], canvas, onLost, draws: 0};
  window.cues.push(cue);
  await new Promise(done => { cue.release = done; });
  return {
    draw(dt, snapshot) {
      cue.speaking = snapshot.characters[0].speaking;
      if (cue.fail) throw Error("synthetic draw failed");
      ctx.fillStyle = "#168cff"; ctx.fillRect(0, 0, 3, 3);
      cue.draws++;
    },
    dispose() { cue.disposed = true; }
  };
}
"""


def visit(me, cid):
    count = len(me.greetings)
    assert me.run("return host.visitCharacter(value)", cid)
    me.page.locator("#arrival-curtain").wait_for(state="hidden")
    assert len(me.greetings) == count + 1
    request_id, recovery = me.greetings[-1]
    assert recovery is None
    assert me.run("""return host.currentThread().messages.filter(m => m.source === 'presence_arrival'
        && m.requestId === value && m.status === 'sent').length === 1""", request_id)
    me.until("return window.cues.at(-1)?.id === value", cid)


def stage(visitor, hold=None):
    me = visitor(phone=True, reduced_motion="no-preference")
    install_art(me, hold=hold)
    me.connect()
    # Use the same synthetic, successful arrival as the visit tests. Never call a model.
    me.greetings, _ = arrivals(me)
    for path, body in [
        ("/modules/character-stage/approved-source.mjs", """export function createApprovedSource(){
            return {loadAssets:async id=>id, dispose(){}}; }"""),
        ("/modules/character-stage/webgl.mjs", RENDERER),
        ("/spine-stage/spine-webgl-3.8.95.mjs", "export default {};"),
    ]:
        me.page.route(me.site.origin + path, resource(body, "text/javascript"))
    me.run("""host.state.featurePreferences.dynamicPortraits=true;
      window.cues=[]; window.stage=document.querySelector('#scene-stage');
      window.still=document.querySelector('#stage-character-art');
      window.readFrame=()=> {
        const canvas=stage.querySelector('.single-spine canvas'), style=getComputedStyle(still);
        return {still:!still.hidden && style.visibility==='visible' && +style.opacity>0,
          canvas:canvas ? +getComputedStyle(canvas).opacity : 0,
          pixel:canvas?.getContext('2d').getImageData(1,1,1,1).data[3] || 0,
          copies:stage.querySelectorAll('.stage-character-art-outgoing').length};
      };""")
    if hold is not None:
        with me.page.expect_request(me.site.origin + f"/synthetic/{FENNI}.webp"):
            visit(me, FENNI)
    else:
        visit(me, FENNI)
    return me


DYNAMIC = dict(still=False, canvas=1, pixel=255, copies=0)
STILL = dict(still=True, canvas=0, pixel=0, copies=0)


def test_late_still_never_paints_over_a_running_actor(visitor):
    pending = []
    me = stage(visitor, hold=pending)
    me.run("cues[0].release()")
    me.until("return stage.dataset.spineReady==='true'")
    assert pending
    me.run("""window.overlap=[];
        new MutationObserver(()=>{ if(stage.dataset.spineReady==='true') overlap.push(readFrame()); })
          .observe(still,{attributes:true});""")
    for finish in pending:
        finish()
    me.until("return still.naturalHeight===1024 && !still.hidden")
    frames = me.run("""for(let i=0;i<5;i++) {
          await new Promise(requestAnimationFrame); overlap.push(readFrame());
        } return overlap""")
    assert frames and all(frame == DYNAMIC for frame in frames)
    assert me.run("cues[0].onLost();return readFrame()") == STILL


@pytest.mark.parametrize("fail", [False, True])
def test_static_until_a_successful_draw_and_after_context_loss(visitor, fail):
    me = stage(visitor)
    me.until("return still.naturalHeight===1024 && !still.dataset.stageEnter")
    assert me.run("return readFrame()") == STILL
    # Resolve and inspect in the same task, before a CSS fade can catch up.
    frame = me.run("""cues[0].fail=value;cues[0].release();
        await new Promise(requestAnimationFrame); return readFrame()""", fail)
    assert frame == (STILL if fail else DYNAMIC)
    if not fail:
        assert me.run("cues[0].onLost();return readFrame()") == STILL
    assert me.run("return cues[0].disposed && !stage.querySelector('.single-spine canvas')")


def test_late_actor_cannot_claim_a_new_visit(visitor):
    me = stage(visitor)
    me.run("host.go('home')")
    visit(me, LIFU)
    me.until("return still.dataset.expressionCharacterId===value && !still.dataset.stageEnter", LIFU)
    me.run("cues[0].release()")
    me.until("return cues[0].disposed")
    assert me.run("return readFrame()") == STILL
    assert me.run("return !cues[0].canvas.isConnected && !cues[0].draws")
    me.run("cues.at(-1).release()")
    me.until("return stage.dataset.spineReady==='true'")
    assert me.run("return readFrame()") == DYNAMIC
    me.run("host.go('home')")
    assert me.run("return !stage.querySelector('.single-spine') && still.hidden")


def test_a_wardrobe_reselection_retires_the_previous_preview(visitor):
    me = stage(visitor)
    me.run("""cues[0].release();
        // Substitute only the synthetic outfit rig. Keep the catalog and mirror UI.
        host.wardrobe().preview=(id,item)=>item ? {bind:()=>async()=>item.id} : null;""")
    me.until("return stage.dataset.spineReady==='true'")
    me.page.locator("#stage-more").click()
    me.page.locator(".menu").get_by_text("更换装甲", exact=True).click()
    choices = me.page.locator(".wardrobe-sheet .outfit")
    me.until("return cues.length===2")
    choices.nth(1).click()
    me.until("return cues.length===3")
    choices.nth(0).click()
    me.until("return cues.length===4")
    choices.nth(1).click()
    me.until("return cues.length===5")
    me.run("""for(const cue of cues.slice(1,4)) cue.release();
        window.mirror=document.querySelector('.fitting-mirror');
        window.fitStill=mirror.querySelector('img');
        window.fitVisible=()=>!fitStill.hidden && getComputedStyle(fitStill).visibility==='visible'
          && +getComputedStyle(fitStill).opacity>0;""")
    me.until("return cues.slice(1,4).every(c=>c.disposed) && fitStill.naturalHeight===1440 && fitVisible()")
    assert me.run("""return mirror.dataset.ready==='false' && cues.slice(1,4).every(c=>!c.canvas.isConnected)
        && mirror.querySelectorAll('canvas').length===1 && +getComputedStyle(cues[4].canvas).opacity===0""")
    assert me.run("""cues[4].release();await new Promise(requestAnimationFrame);
        return mirror.dataset.ready==='true' && !fitVisible()
            && +getComputedStyle(cues[4].canvas).opacity===1""")
    assert me.run("cues[4].onLost();return fitVisible() && !mirror.querySelector('canvas')")
    me.page.locator(".wardrobe-sheet").get_by_role("button", name="返回", exact=True).click()
    assert me.run("return !host.wardrobe().current(value) && readFrame().canvas===1", FENNI)


def test_a_live_mouth_cue_survives_first_draw_without_reviving_the_still(visitor):
    me = stage(visitor)
    me.run("""host.state.playingActivity='probe';
        const line={id:'live', requestId:'live',characterId:host.state.selected};
        window.speaker=host.gameSpeaker('probe',line,true);
        speaker.setSpeaking(true);cues[0].release()""")
    me.until("return stage.dataset.spineReady==='true'")
    assert me.run("host.setMouth('old',false);return cues[0].speaking")
    assert me.run("speaker.setSpeaking(false);return !cues[0].speaking")
    assert me.run("speaker.stop();host.state.playingActivity=null;return readFrame()") == DYNAMIC
