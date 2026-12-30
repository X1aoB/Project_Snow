"""Exercise the Android release against a synthetic backend, with no external network.

The document and API are served on loopback. Playwright reads payloads straight
from a verified APK. This is a browser contract test, not a device installation.
"""

import argparse
import collections
import hashlib
import json
import logging
import mimetypes
import os
import re
import sys
import tempfile
import time
import traceback
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

APP = Path(__file__).resolve().parents[2]
if not __package__:
    sys.path.insert(0, str(APP))


VOICE_PROBE = """
        window.playback={starts:0,decodes:0,stops:0,lip:[],requests:0,elapsed:0};
        if (window.AudioContext) {
            playback.otherAudio = new window.AudioContext();
            playback.otherTrack = playback.otherAudio.createOscillator();
            const volume = playback.otherAudio.createGain();
            volume.gain.value = 0;
            playback.otherTrack.connect(volume).connect(playback.otherAudio.destination);
            playback.otherTrack.onended = () => playback.otherStopped = true;
            playback.otherTrack.start();
            window.addEventListener("pointerdown",()=>playback.otherAudio.resume(),{once:true});
        }
        const network = window.fetch;
        async function gate(kind) {
            if (kind !== playback.hold) return;
            playback.hold = null;
            await new Promise(resolve => { playback.release = resolve; });
            playback.release = null;
        }
        window.fetch = async function(...args) {
            const result = await network.apply(this,args);
            if (result.url.endsWith("/chat/stream")) await gate("chat");
            if (result.url.endsWith("/speak")) await gate("speech");
            return result;
        };
        if(navigator.mediaDevices)navigator.mediaDevices.getUserMedia=async()=>{
            playback.requests++;
            throw Error("no microphone");
        };
"""

SILENT_CLOCK = """
        window.AudioContext=class {
            constructor() {this.state='running';playback.ctx=this;}
            get currentTime(){return playback.elapsed}
            async resume() { this.state='running'; }
            async suspend() { this.state='suspended'; }
            async decodeAudioData(buf) {
                if (!buf.byteLength) throw Error("empty fixture");
                playback.decodes++;
                await gate("decode");
                return {duration:7, length:7000, sampleRate:1000, numberOfChannels:1,
                    getChannelData:()=>new Float32Array(7000).fill(.004)};
            }
            createAnalyser(){return {
                connect:n=>n,disconnect(){},getFloatTimeDomainData:w=>w.fill(.3)
            }}
            createBufferSource(){return {
                connect:n=>n,disconnect(){},start(){playback.starts++}, stop(){playback.stops++}
            }}
        };
"""


NATIVE_AUDIO = """
    // Route the test graph to a zero-gain node without replacing the browser's
    // decoder, AudioBufferSourceNode, stop(), ended or Web Audio clock.
    window.AudioContext = class extends window.AudioContext {
        constructor() {
            super();
            playback.ctx = this;
            playback.sources = [];
            this.mute = this.createGain();
            this.mute.gain.value = 0;
            this.mute.connect(this.destination);
        }
        async decodeAudioData(bytes) {
            const decoded = await super.decodeAudioData(bytes);
            const data = decoded.getChannelData(0);
            if (!data.some(value => Math.abs(value) > .001)) throw Error("empty test tone");
            playback.decodes++;
            playback.samples = data.length;
            // Leave a generous margin between the exit gesture and natural end.
            const buffer = this.createBuffer(1, this.sampleRate * 12, this.sampleRate);
            const target = buffer.getChannelData(0);
            for (let i = 0; i < target.length; i++) target[i] = data[i % data.length];
            return buffer;
        }
        createBufferSource() {
            const node = super.createBufferSource();
            const {connect, start, stop} = node;
            const row = {real:node instanceof AudioBufferSourceNode, samples:playback.samples};
            node.connect = (dest,...args) =>
                connect.call(node,dest === this.destination ? this.mute : dest,...args);
            node.start = (...args) => {
                row.begin = this.currentTime;
                row.duration = node.buffer.duration;
                playback.sources.push(row);
                playback.starts++;
                start.apply(node,args);
            };
            node.stop = (...args) => {
                row.delay = this.currentTime - row.begin;
                playback.stops++;
                stop.apply(node,args);
            };
            node.addEventListener("ended", () => row.ended = true);
            return node;
        }
    };
"""


def native_exits(page, actor, wait):
    def check(count):
        wait(f"playback.sources[{count - 1}]?.ended === true")
        assert page.evaluate("[playback.starts,playback.stops,playback.decodes]") == [count] * 3
        assert page.evaluate("playback.lip.at(-1)===false && playback.ctx.mute.gain.value===0")
        source = page.evaluate("playback.sources.at(-1)")
        assert source["real"] and source["samples"] > 0 and 0 <= source["delay"] < source["duration"]
        return source

    back = check(1)
    page.evaluate("id=>testUI.openCharacter(id)", actor)
    wait("!testUI.busy()")
    page.locator("#message-input").fill("本机语音测试")
    page.locator("#send-message").tap()
    wait("playback.starts===2 && !testUI.busy()")
    page.locator("#stage-more").tap()
    page.get_by_text("离开芬妮身边，用通讯器聊", exact=True).tap()
    wait("testUI.host.currentThread().channel==='text' && !testUI.busy()")
    return {"after_back": back, "second_auto_menu_exit": check(2)}


def voice_cycle(page, site, actor, wait, baseline, group, other, native_audio, *, paged):
    """Use the site's synthetic speaker and a controllable silent Web Audio clock."""
    from mobile.tests.phone_voice import exit_cases

    # PhoneSite has one synthetic login shared by its chat and voice stubs.
    from tests.browser.site import KEY

    page.evaluate("""()=>{
        const original=testUI.host.setMouth;
        testUI.host.setMouth=(id,on)=>{playback.lip.push(on);return original(id,on)};
        testUI.go("page","voices");
    }""")
    panel = page.locator(".pbody")
    panel.locator(".cast-grid").wait_for()
    panel.get_by_role("button", name="填写", exact=True).tap()
    dialog = page.locator("dialog[open]")
    dialog.get_by_label("百炼 API Key").fill(KEY)
    dialog.locator("select").select_option("tab")
    dialog.get_by_role("button", name="保存", exact=True).tap()
    panel.get_by_text("已经填好", exact=True).wait_for()
    panel.get_by_label("选择复刻角色").select_option(actor)
    panel.get_by_role("button", name="抽一个", exact=True).tap()
    panel.get_by_role("button", name="就是她了", exact=True).tap()
    panel.get_by_text("现在的声音", exact=True).wait_for()
    if not baseline:
        panel.get_by_label("选择复刻角色").select_option(other)
        panel.get_by_role("button", name="抽一个", exact=True).tap()
        panel.get_by_role("button", name="就是她了", exact=True).tap()
        panel.get_by_text("现在的声音", exact=True).wait_for()
        wait(f"projectSnowVoice.offered({json.dumps(other)})")
    wait("!!window.projectSnowVoice")
    page.evaluate(
        """async ([id,paged])=>{
        if(!projectSnowVoice.automatic())throw Error("expected automatic voice");
        projectSnowVoice.prime();
        await testUI.host.openCharacter(id);
        const visit=testUI.host.visitCharacter(id);
        if(paged)playback.visit=visit.then(()=>{ playback.arrived=true; });
        else await visit;
    }""",
        [actor, paged],
    )
    page.wait_for_selector('#chat-app[data-channel="in_person"]')
    # A voiced arrival now waits for progress on the audio clock. Waiting for
    # the entire visit first would trip the player's real stalled-audio guard.
    wait("playback.starts || (playback.arrived && !testUI.busy())" if paged else "!testUI.busy()")
    if not page.evaluate("playback.starts"):
        if paged:
            assert site.count("voice") == 0
        page.evaluate("""()=>{
            void testUI.host.submitUserBlocks([{type:'speech',text:'一起看看今天的安排。'}]);
        }""")
    print(
        "test actor available",
        page.evaluate("projectSnowVoice.offered(testUI.host.state.selected)"),
        "ready",
        page.evaluate("projectSnowVoice.expects(testUI.host.state.selected)"),
        flush=True,
    )
    wait("playback.starts===1")
    page.evaluate("playback.elapsed=.35")
    if paged:
        page.evaluate("playback.visit")
        wait("!testUI.busy()")
    wait("playback.lip.includes(true)")
    count = site.count("voice")
    assert count == 1
    page.evaluate("""()=>{
        SnowPhone.pause();
        Object.defineProperty(document,"hidden",{configurable:true,value:true});
        document.dispatchEvent(new Event("visibilitychange"));
    }""")
    wait("playback.ctx.state==='suspended'&&playback.lip.at(-1)===false")
    page.wait_for_timeout(360)
    page.evaluate("""()=>{
        delete document.hidden;
        document.dispatchEvent(new Event("visibilitychange"));
        SnowPhone.resume();
        playback.elapsed=.72;
    }""")
    wait("playback.ctx.state==='running'&&playback.lip.at(-1)===true")
    assert page.evaluate("SnowPhone.back() && location.hash===testUI.afterBack")
    page.wait_for_timeout(350)
    page.evaluate("playback.elapsed=1.1")
    page.wait_for_timeout(120)
    after = page.evaluate("[playback.starts,playback.stops,playback.lip.at(-1)]")
    print("after native back [starts, stops, mouth]", after, flush=True)
    if baseline:
        assert after == [1, 0, True]
        return {"regression_reproduced": True, "after_back": after}
    assert after == [1, 1, False]
    page.evaluate("""()=>{
        SnowPhone.pause();
        Object.defineProperty(document,"hidden",{configurable:true,value:true});
        document.dispatchEvent(new Event("visibilitychange"));
        delete document.hidden;
        document.dispatchEvent(new Event("visibilitychange"));
        SnowPhone.resume();
    }""")
    page.wait_for_timeout(290)
    assert site.count("voice") == count
    assert page.evaluate("!playback.requests&&playback.starts===1&&playback.decodes===1&&playback.stops===1")
    print("one simulated voice, one start, same lip callback resumed", flush=True)
    return {
        "after_back": after,
        "resumed_lip_signal": True,
        "silent_after_exit_and_resume": True,
        "microphone": False,
        "exits": native_exits(page, actor, wait)
        if native_audio
        else exit_cases(page, site, actor, wait, group, other),
    }


def present_stage_pages(page):
    """Present one reply per viewport, then leave all IME reflow to the installed pager."""
    page.locator(".snow-page-meter").wait_for(state="attached")
    page.evaluate("""async () => {
        const {host}=testUI, {reading}=await host.logic();
        reading.setAuto(false);
        const lead='她笑着挥手。', key=host.newId();
        document.querySelector('#stage-narration').textContent=lead;
        const speech='下雪了。\\n一起走吧。\\n走过小桥。\\n看那边。\\n去公园吧。';
        testUI.stageCase={lead,speech};
        if(!reading.present({key,lead,animate:false,message:{id:key,characterId:host.state.selected,
            contentBlocks:[{type:'action',text:lead},{type:'speech',text:speech}]}}))
            throw Error('stage fixture rejected');
        await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
    }""")


def check_stage_pages(page, height, keyboard):
    """Test the current reply, including any new page boundary after showing or hiding the IME."""
    # Font metrics and keyboard height change the number of rows per page.
    # Read the counter only to drive taps. The complete original text, disabled
    # states, geometry, hit testing and reverse trip are checked separately.
    value = page.locator(".snow-page-count").inner_text()
    match = re.fullmatch(r"([1-9]) / ([1-9])", value)
    assert match, value
    current, total = map(int, match.groups())
    assert 1 <= current <= total and 2 <= total <= 5, value
    page.evaluate("() => { testUI.stageCase.parts = []; }")

    def check(number):
        bounds, errors = page.evaluate(
            """([number,total,bottom,ime]) => {
            const expected=testUI.stageCase, bounds={}, errors=new Set();
            const get=s=>document.querySelector(s);
            const verify=(ok,reason)=>{ if(!ok)errors.add(reason); };
            const shell=get('#chat-app'), compact=ime && bottom-40<420;
            bounds.keyboard=shell.dataset.keyboard??null;
            bounds.tightStage=shell.dataset.tightStage??null;
            verify(bounds.keyboard===(ime?'open':null) &&
                bounds.tightStage===(compact?'true':null), 'unexpected keyboard state');
            function visible(selector, minWidth=1, minHeight=1) {
                const n=get(selector), style=getComputedStyle(n);
                const r=n.getBoundingClientRect();
                bounds[selector]=[r.x,r.y,r.width,r.height];
                verify(style.visibility==='visible' && Number(style.opacity)>0 &&
                    r.left>=0 && r.right<=innerWidth && r.top>=40 && r.bottom<=bottom+1 &&
                    r.width>=minWidth && r.height>=minHeight &&
                    n.scrollHeight<=n.clientHeight+1 && n.scrollWidth<=n.clientWidth+1,
                    selector+' clipped');
                for(const [x,y] of [[.5,.5],[.15,.5],[.85,.5],[.5,.15],[.5,.85]])
                    verify(n.contains(document.elementFromPoint(r.x+r.width*x,r.y+r.height*y)),
                        selector+' obscured');
                return r;
            }
            const name=visible('#stage-speaker'), action=visible('#stage-narration',1,15),
                speech=visible('.snow-page',1,15), prev=visible('.snow-page-prev',44,44),
                count=visible('.snow-page-count'), next=visible('.snow-page-next',44,44),
                edit=visible('#message-input',120,40), send=visible('#send-message',40,40);
            const sideBySide=name.right<=action.left && Math.max(name.bottom,action.bottom)<=speech.top;
            // All open keyboards use the side-by-side header. The tighter
            // stage threshold affects available vertical space independently.
            verify((ime ? sideBySide : name.bottom<=action.top && action.bottom<=speech.top) &&
                // Layout can round the sum of two CSS coordinates by one Blink
                // layout unit. Still reject any painted-pixel overlap.
                speech.bottom<=Math.min(prev.top,next.top)+1/64 && prev.right<=count.left &&
                count.right<=next.left &&
                next.right<=get('#stage-quick-menu').getBoundingClientRect().left+1 &&
                Math.max(prev.bottom,next.bottom)<Math.min(edit.top,send.top) && edit.right<=send.left,
                'overlap');
            verify(get('#stage-narration').textContent===expected.lead &&
                get('.snow-page-count').textContent===number+' / '+total &&
                get('.snow-page-prev').disabled===(number===1) &&
                get('.snow-page-next').disabled===(number===total), 'wrong page or action');
            const line=get('.snow-page').textContent;
            if (expected.parts[number-1]===undefined) expected.parts[number-1]=line;
            verify(line.trim() && line===expected.parts[number-1], 'speech changed');
            if (expected.parts.filter(Boolean).length===total)
                verify(expected.parts.join('')===expected.speech,'speech changed or incomplete');
            verify(!get('#message-input').disabled && get('#message-input').value==='一起出发' &&
                !get('#send-message').disabled, 'composer unavailable');
            return [bounds,[...errors]];
        }""",
            [number, total, height - keyboard, bool(keyboard)],
        )
        if errors:
            print("stage geometry", height, keyboard, number, errors, bounds, flush=True)
            raise AssertionError("stage controls unavailable")
        return bounds

    check(current)
    for number in range(current - 1, 0, -1):
        page.locator(".snow-page-prev").tap()
        check(number)
    all_pages = [check(1)]
    for number in range(2, total + 1):
        page.locator(".snow-page-next").tap()
        all_pages.append(check(number))
    for number in range(total - 1, 0, -1):
        page.locator(".snow-page-prev").tap()
        check(number)
    return all_pages


def check_stage_draft(page, bottom):
    """An overflowing draft may scroll, but the final line and caret must fit above the keyboard."""
    field = page.locator("#message-input")

    def measure():
        result = field.evaluate("""async n=>{
            await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
            const style=getComputedStyle(n), box=n.getBoundingClientRect(),
                send=document.getElementById('send-message').getBoundingClientRect();
            const line=parseFloat(style.lineHeight),
                padding=parseFloat(style.paddingTop)+parseFloat(style.paddingBottom),
                border=parseFloat(style.borderTopWidth)+parseFloat(style.borderBottomWidth);
            return {line,padding,border,box:box.height,port:n.clientHeight,scroll:n.scrollHeight,
                horizontal:n.scrollWidth-n.clientWidth,offset:n.scrollTop,overflow:style.overflowY,
                atEnd:n.selectionEnd===n.value.length && document.activeElement===n,
                right:box.right,send:send.left,bottom:Math.max(box.bottom,send.bottom)};
        }""")
        assert (
            result["atEnd"]
            and result["box"] + 1 >= result["border"] + result["padding"] + result["line"]
            and result["port"] + 1 >= result["padding"] + result["line"]
            and result["horizontal"] <= 1
            and result["right"] <= result["send"]
            and result["bottom"] <= bottom + 1
            and result["port"] + result["offset"] + 1 >= result["scroll"]
        ), result
        return result

    # Exceed even the largest four-line editor on these screens.
    field.fill("下雪了。\n一起走。\n去公园。\n过小桥。\n到河边。\n一起出发")
    multi = measure()
    assert multi["scroll"] > multi["port"] and multi["overflow"] in ("auto", "scroll"), multi
    field.fill("一起出发")
    single = measure()
    assert single["scroll"] <= single["port"] + 1, single
    return [single, multi]


def browsercase(site, play, args, package, inventory):
    from tests.browser.site import FENNI, KEY, LIFU, NAMES

    engine = args.engine
    labdir = args.output
    files = inventory["files"]
    document = (args.reference / "public_frontend/index.html").read_text("utf8")
    entry = re.search(r'src="(/app\.[a-f0-9]{16}\.js)"', document)[1]
    modules = {inventory["entry"]: "site-events.js"}
    if not args.baseline:
        from mobile.personal.pack import (
            DEPLOYED_ENTRY,
            FRONT_ENTRY,
            LEGACY_ENTRY,
            PRIOR_ENTRY,
            PUBLIC_146_ENTRY,
            ROLLBACK_ENTRY,
        )

        assert inventory.get("public200", inventory)["entry"] == FRONT_ENTRY
        assert inventory["rollback"]["entry"] == ROLLBACK_ENTRY
        assert inventory["legacy"]["entry"] == LEGACY_ENTRY
        assert inventory["deployed"]["entry"] == DEPLOYED_ENTRY
        assert inventory["public146"]["entry"] == PUBLIC_146_ENTRY
        assert inventory["prior"]["entry"] == PRIOR_ENTRY
        current = (inventory["entry"], FRONT_ENTRY, PUBLIC_146_ENTRY, PRIOR_ENTRY, DEPLOYED_ENTRY)
        modules.update(dict.fromkeys(current))
        modules[ROLLBACK_ENTRY] = "site-events.js"
        modules[LEGACY_ENTRY] = "site-141.js"
        args.web_back_home = args.web_back_home or entry in current
    pinned = entry in modules
    direct_home = not args.baseline and (entry == "/app.178ff6c66ed461f7.js" or args.web_back_home)
    style = "/__snow_android/" + ("6" if args.baseline else "13") + "/phone.css"
    print("site entry", entry, "in APK", pinned, "extension", modules.get(entry), flush=True)
    hit_bytes = {}
    disconnected = False
    slow = []
    browser = getattr(play, engine).launch(
        headless=True,
        executable_path=args.browser,
        args=["--enable-unsafe-swiftshader"] if engine == "chromium" else [],
    )
    ctx = browser.new_context(
        is_mobile=True,
        has_touch=True,
        locale="zh-CN",
        viewport={"width": 390, "height": 844},
        reduced_motion="no-preference" if args.surfaces or args.tour_probe or args.quality else "reduce",
        timezone_id="Asia/Shanghai",
        device_scale_factor=3 if args.quality else 1,
        service_workers="block",
    )
    ctx.set_default_timeout(9000)

    def js(file):
        return package.read("assets/" + file).decode("utf8").replace("https://snow.xiaob.dev", site.origin)

    bridge = js("phone.js")
    if not args.baseline:
        guard = js("letter.js").replace("__LETTER_CHALLENGE__", "f082b44d-6dc0-4914-95dc-e5f069907017")
        bridge = guard.replace("__LETTER_MODE__", "live") + "\n" + bridge

    ctx.add_init_script(
        VOICE_PROBE
        + (NATIVE_AUDIO if args.native_audio else SILENT_CLOCK)
        + """
        localStorage.setItem('project-snow-public:welcome:2','seen');
        window.events=[];
        document.addEventListener('DOMContentLoaded',()=>{
            const image=document.createElement("img");
            image.hidden=true;
            image.src="/non-critical-test-image.svg";
            document.body.append(image);
        },{once:true});
        window.SnowNative={postMessage(value){
            const {op,args}=JSON.parse(value);
            const valid = op !== 'phoneMessage' || [
                /^[a-zA-Z0-9_-]{1,96}$/.test(args.room),
                /^[a-zA-Z0-9_-]{1,96}$/.test(args.sender),
                /^[a-zA-Z0-9_.:-]{1,180}$/.test(args.id),
                Number.isSafeInteger(args.at)
            ].every(Boolean);
            events.push({op,keys:Object.keys(args||{}),kind:args?.kind,reading:args?.reading,valid,
              bubbles:args?.bubbles});
        }};
        """
        + ("delete window.SnowNative;" if args.tour_probe == "web" else bridge)
    )
    hits = collections.Counter()
    if args.quality or args.menu or args.voice_draw:
        ctx.add_init_script("localStorage.setItem('project-snow-public:tour:1','done');")

    def fulfill(route):
        uri = urlsplit(route.request.url)
        path = uri.path
        if not route.request.url.startswith(site.origin + "/"):
            return route.abort()
        if path == "/non-critical-test-image.svg":
            slow.append(route)
            return
        if path == style:
            return route.fulfill(
                content_type="text/css", body="" if args.tour_probe == "no-css" else js("phone.css")
            )
        if path == "/public/v2/letters":
            return route.fulfill(status=429, json={"detail": {"code": "letter_visit_limit"}})
        if path == "/public/v1/config":
            # Plain HTTP lab sites intentionally omit the production game flag.
            # Enable only its UI in this isolated response. No real service.
            response = route.fetch()
            config = response.json()
            config["group_chat"]["features"]["activities"] = True
            if args.quality:
                from mobile.tests.phone_quality import wardrobe

                config["wardrobe"] = wardrobe(package)
                config["group_chat"]["features"]["spine"] = True
            return route.fulfill(response=response, json=config)
        if path == "/public/v2/activities/play":
            return route.fulfill(
                json={
                    "request_id": route.request.post_data_json["request_id"],
                    "usage": {"provider_calls": 1},
                    "answers": [{"text": "一起看雪。"}],
                }
            )
        if path == "/public/v2/activities/note":
            return route.fulfill(json={"memories": {}})
        if path == entry and not uri.query:
            # A future entry receives no APK suffix. The probe exists only
            # in this test process and neither changes state nor starts audio.
            data = (args.reference / "public_frontend" / path[1:]).read_bytes()
            assert hashlib.sha256(data).hexdigest()[:16] == path.split(".")[1]
            if pinned and args.tour_probe != "web":
                hits[path] += 1
                packed = package.read("assets/resident" + path)
                assert data == packed
                hit_bytes[path] = len(packed)
                data = packed + (js(modules[entry]).encode() if modules[entry] else b"")
                if not args.baseline and entry == ROLLBACK_ENTRY:
                    data += js("site-142.js").encode()
                if not args.baseline and entry in (ROLLBACK_ENTRY, LEGACY_ENTRY):
                    data += js("site-sync.js").encode()
            # This suite uses a temporary loopback origin and read-only
            # behavior probes. A separate offline-origin suite retains the
            # original application bytes. Do not alter production guards.
            if args.web_back_home:
                data = data.replace(b"https://snow.xiaob.dev", site.origin.encode())
            data += (
                b"\n;window.testUI={host,go,featureEmit,openCharacter,openGroup,loadOptionalModule,setAccount,"
                b"mouth:()=>singleSpine?.externalSpeaking,busy:globalRequestBusy,first:()=>firstScreenSettled};"
            )
            data += b"window.testUI.afterBack=" + (b"'#home';" if direct_home else b"'#list';")
            return route.fulfill(content_type="text/javascript", body=data)
        if (
            path in files
            and not uri.query
            and route.request.method == "GET"
            and "range" not in route.request.headers
        ):
            hits[path] += 1
            data = package.read("assets/resident" + path)
            hit_bytes[path] = len(data)
            assert path not in modules
            return route.fulfill(
                content_type={
                    ".js": "text/javascript",
                    ".mjs": "text/javascript",
                    ".css": "text/css",
                    ".atlas": "text/plain",
                }.get(Path(path).suffix, mimetypes.guess_type(path)[0] or "application/octet-stream"),
                body=data,
            )
        if disconnected:
            return route.abort("internetdisconnected")
        return route.continue_()

    ctx.route("**/*", fulfill)
    page = ctx.new_page()
    # Chromium can report an observer loop exclusively as a window error.
    # Count all reports without intercepting events or retaining message bodies.
    page.add_init_script("""
        window.mobileLabErrors = {uncaught:0,rejections:0,resize:0};
        window.addEventListener("error", e=>{
            mobileLabErrors.uncaught++;
            if (/ResizeObserver/i.test(e.message || "")) mobileLabErrors.resize++;
        }, {capture:true,passive:true});
        window.addEventListener("unhandledrejection", ()=>mobileLabErrors.rejections++, {passive:true});
    """)

    def wait(js):
        mark = time.monotonic() + 17
        while not page.evaluate(js):
            if time.monotonic() > mark:
                print("unmet browser assertion", js, flush=True)
                raise AssertionError("wait failed")
            page.wait_for_timeout(60)

    errors = []

    def report(e):
        errors.append(e.name)

    page.on("pageerror", report)
    failed = []

    def response_failed(resp):
        if resp.status < 400:
            return
        path = urlsplit(resp.url).path
        kind = next((label for label in ("group", "voice", "activities", "chat") if label in path), "other")
        if args.voice_draw:
            # Fixed API names only, never parameters, account identifiers or bodies.
            if re.fullmatch(r"/public/v[12]/[a-z-]+(?:/[a-z-]+)?", path):
                kind = path
        failed.append((resp.status, kind))

    page.on("response", response_failed)
    try:
        begin = time.monotonic()
        page.goto(site.origin + "/#home", wait_until="domcontentloaded")
        if args.tour_probe:
            from mobile.tests.phone_surface import review_tour

            wait("!!window.testUI && document.readyState!=='loading'")
            assert len(slow) == 1
            slow.pop().fulfill(content_type="image/svg+xml", body='<svg xmlns="http://www.w3.org/2000/svg"/>')
            wait("testUI.first() && !!testUI.host.groups()")
            result = review_tour(page, wait, labdir, args.tour_probe)
            result.update(
                apk_sha256=args.apk_sha256,
                entry=entry,
                engine=engine,
                window_errors=page.evaluate("mobileLabErrors"),
            )
            (labdir / "frames.json").write_text(json.dumps(result, indent=2), "utf8")
            assert not errors and not any(result["window_errors"].values())
            return
        wait("window.SnowPhone && events.some(entry=>entry.op==='phoneScope')")
        if pinned:
            wait("events.some(entry=>entry.op==='ready')")
        if args.voice_draw:
            from mobile.tests.android_voice_draw import public_voice

            slow.pop().fulfill(content_type="image/svg+xml", body='<svg xmlns="http://www.w3.org/2000/svg"/>')
            wait("testUI.first() && !!testUI.host.groups()")
            result = public_voice(page, wait, FENNI)
            assert not errors and not any(page.evaluate("mobileLabErrors").values())
            result.update(engine=engine, apk_sha256=args.apk_sha256, entry=entry, pinned=pinned,
                          response_errors=failed)
            assert not any("voice" in category for _, category in failed)
            (labdir / "public-voice.json").write_text(json.dumps(result, indent=2), "utf8")
            return
        if args.menu:
            from mobile.tests.phone_quality import menu

            slow.pop().fulfill(content_type="image/svg+xml", body='<svg xmlns="http://www.w3.org/2000/svg"/>')
            wait("testUI.first() && !!testUI.host.groups()")
            menu(page, wait, args, entry)
            assert not errors and not any(page.evaluate("mobileLabErrors").values())
            return
        if args.quality:
            from mobile.tests.phone_quality import review

            slow.pop().fulfill(content_type="image/svg+xml", body='<svg xmlns="http://www.w3.org/2000/svg"/>')
            wait("testUI.first() && !!testUI.host.groups()")
            result = review(page, wait, hits, args, entry, entry == DEPLOYED_ENTRY)
            result.update(errors=errors, failed=failed, browser_errors=page.evaluate("mobileLabErrors"))
            (labdir / "quality.json").write_text(json.dumps(result, indent=2), "utf8")
            assert not errors and not any(result["browser_errors"].values())
            return
        first_frame = round((time.monotonic() - begin) * 1000)
        assert len(slow) == 1 and page.evaluate("document.readyState !== 'complete'")
        page.locator(".tabs [data-tab=list]").tap()
        page.wait_for_selector("#chat-app[data-view='list']")
        assert page.evaluate("document.readyState !== 'complete'")
        slow.pop().fulfill(
            content_type="image/svg+xml",
            body='<svg width="1" height="1" xmlns="http://www.w3.org/2000/svg"></svg>',
        )
        print("interactive before delayed image", first_frame, "ms", flush=True)
        wait("window.testUI?.first() && window.SnowPhone && !!window.testUI.host.groups()")
        elapsed = round((time.monotonic() - begin) * 1000)
        page.wait_for_timeout(120)
        cold = {
            "urls": len(hits),
            "bytes": sum(hit_bytes.values()),
            "elapsed_ms": elapsed,
            "first_frame_ms": first_frame,
            "early_input": True,
        }
        print("ready", engine, len(hits), "resident URLs", sum(hit_bytes.values()), "bytes", flush=True)
        if args.surfaces:
            from mobile.tests.phone_surface import surface_cases

            assert not args.baseline and entry == inventory["entry"]
            result = surface_cases(page, wait, labdir, engine)
            assert not errors and all(code == 403 and kind == "other" for code, kind in failed)
            result.update(
                apk_sha256=args.apk_sha256,
                entry=entry,
                engine=engine,
                window_errors=page.evaluate("mobileLabErrors"),
            )
            assert not any(result["window_errors"].values())
            (labdir / f"surface-{engine}.json").write_text(json.dumps(result, indent=2), "utf8")
            return
        if args.sync_only:
            from mobile.tests.phone_cloud import sync_cases

            checks = sync_cases(page, wait, args.invitation)
            assert not errors and all(code == 403 and kind == "other" for code, kind in failed)
            window_errors = page.evaluate("mobileLabErrors")
            assert not any(window_errors.values())
            result = dict(
                apk_sha256=args.apk_sha256,
                entry=entry,
                pinned=pinned,
                engine=engine,
                checks=checks,
                window_errors=window_errors,
            )
            (labdir / f"sync-{engine}.json").write_text(json.dumps(result, indent=2), "utf8")
            return
        page.evaluate("SnowPhone.insets(42,28,0)")
        for tab in ["me", "home", "list", "me"]:
            page.locator(".tabs [data-tab=" + tab + "]").click()
            if tab == "me":
                page.locator("#phone-settings").wait_for()
            if args.baseline:
                assert page.evaluate("SnowPhone.back()") is False
            else:
                if tab != "home":
                    assert page.evaluate("SnowPhone.back() && location.hash==='#home'")
                assert page.evaluate("SnowPhone.back()") is False
                assert page.evaluate("!events.some(e=>e.op==='backHint')")
        if not args.baseline:
            page.locator(".tabs [data-tab=me]").click()
            wait("events.some(e=>e.op==='homeState')")
        page.locator("#phone-settings").click()
        assert page.evaluate("events.some(e=>e.op==='phoneOptions')")
        page.evaluate('testUI.go("page","view")')
        page.wait_for_selector("#phone-settings")
        page.wait_for_timeout(130)
        page.evaluate("SnowPhone.status(true,true)")
        assert (
            page.locator("#phone-settings").count() == 1
            and "通知已开" in page.locator("#phone-settings").inner_text()
        )
        assert "浏览器不支持系统通知" not in page.locator("#page-surface").inner_text()
        page.locator("#phone-settings").scroll_into_view_if_needed()
        page.screenshot(path=labdir / f"{engine}-options.png")
        page.evaluate("SnowPhone.status(false,false)")
        page.evaluate('testUI.go("page","about")')
        page.wait_for_selector("#page-surface .pbody h1")
        root_back = (
            "!SnowPhone.back()"
            if args.baseline
            else "SnowPhone.back() && location.hash==='#home' && !SnowPhone.back()"
        )
        if args.web_back_home:
            assert page.evaluate(root_back)
        else:
            assert page.evaluate("SnowPhone.back() && location.hash==='#page/me' && " + root_back)
        page.evaluate('testUI.go("list")')
        page.locator("button.row-main[data-character]").first.click()
        page.wait_for_selector('#chat-app[data-view="chat"]')
        chat_back = "SnowPhone.back() && location.hash===testUI.afterBack && " + (
            "!SnowPhone.back() && !events.some(e=>e.op==='backHint')" if direct_home else root_back
        )
        assert page.evaluate(chat_back)
        print("back tabs/settings/chat OK", flush=True)
        page.evaluate("void testUI.host.openConnect()")
        box = page.locator("dialog[open]")
        box.locator("input[type=password]").first.fill(KEY)
        box.get_by_role("button", name="接通", exact=True).click()
        box.wait_for(state="detached")
        page.evaluate("people => void testUI.host.groups().composeGroup(people)", [FENNI, LIFU])
        box.locator("input").first.fill("行前安排")
        box.locator("button[type=submit]").click()
        box.wait_for(state="detached")
        page.locator("#chat-app[data-surface='text:text']").wait_for()
        field = page.locator(".group-composer textarea[aria-label]").first
        field.wait_for()
        if args.gathering_size:
            from mobile.tests.phone_surface import gathering_size

            assert not args.baseline and entry == inventory["entry"]
            layout = gathering_size(page, wait)
            assert not errors and not failed
            result = dict(
                apk_sha256=args.apk_sha256,
                entry=entry,
                engine=engine,
                layout=layout,
                window_errors=page.evaluate("mobileLabErrors"),
            )
            assert not any(result["window_errors"].values())
            (labdir / "gathering.json").write_text(json.dumps(result, indent=2), "utf8")
            return
        samples = []
        page.wait_for_timeout(2200)
        for w, h in [(320, 640), (360, 740), (390, 844), (412, 915), (480, 820), (600, 900)]:
            page.set_viewport_size({"width": w, "height": h})
            for scale in [1, 1.3]:
                for keyboard in [0, round(h * 0.39)]:
                    page.evaluate(
                        "([s,k])=>{document.documentElement.style.setProperty('--fs',String(s)); "
                        "SnowPhone.insets(38,26,k)}",
                        [scale, keyboard],
                    )
                    # WebKit's inset write and textarea resize happen on
                    # different animation frames under CPU load.
                    page.evaluate("""()=>new Promise(resolve=>requestAnimationFrame(
                      ()=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve()))))""")
                    check = field.evaluate("""a=>{
                    const r=a.getBoundingClientRect(),f=a.closest('form'),s=getComputedStyle(a),
                        b=f.querySelector('.csend').getBoundingClientRect(),t=f.getBoundingClientRect();
                    return {width:r.width, height:r.height, bottom:r.bottom,
                        sendBottom:b.bottom,overall:t.bottom,
                    text:a.scrollHeight,available:a.clientHeight,
                    noOverflow:f.scrollWidth<=f.clientWidth+1&&r.left>=0&&b.right<=innerWidth+1,
                    unit:parseFloat(s.lineHeight)+parseFloat(s.paddingTop)+parseFloat(s.paddingBottom)}}""")
                    samples.append([w, h, scale, keyboard, check])
                    assert (
                        check["noOverflow"]
                        and check["bottom"] <= h - keyboard + 1
                        and check["sendBottom"] <= h - keyboard + 1
                        and check["width"] >= 188
                        and check["available"] + 1 >= check["unit"]
                        and check["available"] + 2 >= check["text"]
                    ), samples[-1]
                    if w in (320, 390, 480) and scale == 1.3:
                        page.screenshot(path=labdir / f"{engine}-group-{w}-{keyboard}.png")
        print("group samples", len(samples), flush=True)
        page.set_viewport_size({"width": 390, "height": 844})
        page.evaluate("SnowPhone.insets(40,26,0)")
        field.fill("一起走吧。")
        page.locator(".group-composer").evaluate("form=>form.requestSubmit()")
        wait("events.some(e=>e.op==='phoneMessage'&&e.kind==='group')")
        wait("!testUI.host.groups().busy && !testUI.busy()")
        group = page.evaluate("testUI.host.groups().selectedId")
        assert page.evaluate(chat_back)
        page.evaluate("id => testUI.openCharacter(id)", FENNI)
        if direct_home:
            wait("document.getElementById('message-input').placeholder==='发点什么'")
            print("phone ordinary text placeholder OK", flush=True)
        page.locator("#message-input").fill("回到基地。")
        page.locator("#send-message").click()
        wait("events.some(e=>e.op==='phoneMessage'&&e.kind==='thread')")
        assert page.evaluate(
            "events.filter(e=>e.op==='phoneMessage').every(e=>!e.keys.some(k=>/text|body|content|token|credential/i.test(k)))"
        )
        print(
            "real synthetic committed group/solo events",
            page.evaluate("events.filter(e=>e.op==='phoneMessage').map(e=>e.kind)"),
            flush=True,
        )
        wait("!testUI.busy()")
        print(
            "event metadata",
            page.evaluate("events.filter(e=>e.op==='phoneMessage').map(e=>[e.kind,e.valid,e.reading])"),
            flush=True,
        )
        assert page.evaluate("events.filter(e=>e.op==='phoneMessage').every(e=>e.valid&&e.reading)")
        assert page.evaluate("SnowPhone.back() && location.hash===testUI.afterBack")
        page.evaluate("""() => {
            window.roomEventKeys = [];
            window.addEventListener("snow:open-room", event => {
                roomEventKeys.push(Object.keys(event.detail).sort().join(","));
            });
        }""")
        page.evaluate(
            """id => window.dispatchEvent(new CustomEvent('snow:open-room',
            {detail:{kind:"group",room:id,remote:false}}))""",
            group,
        )
        page.wait_for_timeout(70)
        assert page.evaluate("location.hash===testUI.afterBack")
        page.evaluate("id=>SnowPhone.open('group',id,'wrong',false)", group)
        page.wait_for_timeout(70)
        assert page.evaluate("location.hash===testUI.afterBack")
        page.evaluate("SnowPhone.pause()")
        page.evaluate("id=>SnowPhone.open('group',id,'',false)", group)
        assert page.evaluate("location.hash===testUI.afterBack")
        page.evaluate("SnowPhone.resume()")
        wait("location.hash==='#chat'&&testUI.host.groups().visible")
        assert page.evaluate("SnowPhone.back() && location.hash===testUI.afterBack")
        page.evaluate("void testUI.host.openConnect()")
        page.wait_for_selector("dialog[open]")
        page.evaluate("id=>SnowPhone.open('thread',id,'',false)", FENNI)
        assert page.evaluate("location.hash===testUI.afterBack&&!!document.querySelector('dialog[open]')")
        assert page.evaluate("SnowPhone.back()")
        wait("location.hash==='#chat'&&!testUI.host.groups().visible")
        assert page.evaluate("roomEventKeys.length===4&&roomEventKeys.every(keys=>keys==='kind,remote,room')")
        print("real tap thread / group / foreign account OK", flush=True)
        wait("!testUI.busy()")
        for label in ["奈莉德", "胧嫣"]:
            page.evaluate("id=>testUI.host.openCharacter(id)", NAMES[label])
            page.evaluate("id=>testUI.host.visitCharacter(id)", NAMES[label])
            page.locator('#chat-app[data-channel="in_person"]').wait_for()
            page.locator("#arrival-curtain").wait_for(state="hidden")
            plate = page.locator("#stage-speaker")
            plate.wait_for(state="visible")
            assert plate.evaluate("""n => {
                const box=n.getBoundingClientRect();
                return n.contains(document.elementFromPoint(box.x+box.width/2, box.y+box.height/2));
            }""")
            assert label in plate.inner_text()
            assert plate.evaluate("n=>n.scrollHeight<=n.clientHeight+1&&n.scrollWidth<=n.clientWidth+1")
            page.screenshot(path=labdir / f"{engine}-speaker-{label}.png")
        # Only the new resident entry uses the expanded dialogue with its
        # own action row. Keep the compact keyboard contract on older sites.
        paged = not args.baseline and "public200" in inventory and entry == inventory["entry"]
        face = []
        for width, h in [(320, 640), (390, 844), (480, 820)]:
            page.set_viewport_size({"width": width, "height": h})
            page.locator("#message-input").fill("一起出发")
            if paged:
                present_stage_pages(page)
            for kb in [0, round(h * 0.38), round(h * 0.4), 0]:
                if paged:
                    # Focus may survive a page tap or a change of width.
                    # Keep the field active across native inset changes.
                    page.locator("#message-input").focus()
                    assert page.evaluate("document.activeElement.id==='message-input'")
                page.evaluate("k=>SnowPhone.insets(40,24,k)", kb)
                page.wait_for_timeout(260)
                result = page.evaluate("""() => {
                    const box=id=>document.querySelector(id).getBoundingClientRect(),
                        stage=box('#scene-stage'),
                        name=document.querySelector('#stage-speaker'),
                        talk=box('#stage-dialogue'),entry=box('#message-input');
                    const actor=document.querySelector('.scene-stage .single-spine')||
                        document.querySelector('#stage-character-art');
                    return {stage:[stage.width,stage.height,actor.offsetWidth,actor.offsetHeight],
                        name:name?.scrollWidth <= name?.clientWidth+1&&
                            name?.scrollHeight <= name?.clientHeight+1,
                        edit:[entry.top,entry.bottom],dialogue:[talk.top,talk.bottom],editWidth:entry.width};
                }""")
                face.append([width, h, kb, result])
                assert (
                    result["name"]
                    and result["edit"][1] <= h - kb + 1
                    and result["dialogue"][1] < result["edit"][0]
                ), face[-1]
                assert result["stage"][:2] == [width, h], face[-1]
                if paged:
                    result["pages"] = check_stage_pages(page, h, kb)
                    if kb:
                        result["draft"] = check_stage_draft(page, h - kb)
                elif kb:
                    assert result["dialogue"][1] - result["dialogue"][0] < 60, face[-1]
                if len(face) % 4 == 0:
                    assert len(set(tuple(f[3]["stage"]) for f in face[-4:])) == 1, face[-4:]
                if width <= 390 and kb in [0, round(h * 0.4)]:
                    page.screenshot(path=labdir / f"{engine}-face-{width}-{kb}.png")
        print("keyboard face", len(face), "stable", flush=True)
        page.evaluate(
            """()=>{
                window.resumes=[];
                window.pauses=0;
                window.addEventListener('snow:pause',()=>pauses++);
                window.addEventListener('snow:resume',e=>resumes.push(e.detail));
                for(let i=0;i<5;i++){
                    SnowPhone.pause();SnowPhone.pause();SnowPhone.resume();SnowPhone.resume();
                }
            }"""
        )
        assert page.evaluate(
            "pauses===5&&resumes.length===5&&resumes.every(e=>e.timeZone==='Asia/Shanghai'&&e.offsetMinutes===480)"
        )
        print("sleep and resume OK", flush=True)
        # Cut off the synthetic site after opening. These exact versioned URLs
        # must still load, including the two on-demand voice modules.
        disconnected = True
        resources = (
            [
                next(path for path in files if path.startswith(prefix) and path.endswith(ext))
                for prefix, ext in (
                    ("/ui/voice.", ".js"),
                    ("/ui/voices.", ".js"),
                    ("/spine-stage/objects/", ".webp"),
                    ("/wardrobe/", ".webp"),
                    ("/media/", ".webp"),
                    ("/assets/scene-art/", ".webp"),
                )
            ]
            if pinned
            else []
        )
        available = not resources or page.evaluate(
            """async paths=>{
            const [voice,voices,...art]=paths;
            await Promise.all([import(voice),import(voices)]);
            const online=await Promise.all(art.map(async url=>{
                const img=new Image();img.src=url;await img.decode();
                return img.naturalWidth>0&&img.naturalHeight>0;
            }));
            return online.every(Boolean);
        }""",
            resources,
        )
        assert available
        print("offline checks for the matching APK entry", len(resources), flush=True)
        disconnected = False
        assert set(modules).intersection(hits) == ({entry} if pinned else set())
        assert page.evaluate("events.filter(e=>e.op==='ready').length") == int(pinned)
        voice = voice_cycle(
            page, site, FENNI, wait, args.baseline, group, LIFU, args.native_audio, paged=paged
        )
        if not args.baseline and engine == "chromium":
            print("independent audio", page.evaluate("[playback.otherAudio.state,!!playback.otherStopped]"))
            assert page.evaluate("!playback.otherStopped && playback.otherAudio.state==='running'")
            page.evaluate("playback.otherTrack.stop();void playback.otherAudio.close()")
            voice["unrelated_silent_oscillator_uninterrupted"] = True
        assert not failed
        window_errors = page.evaluate("mobileLabErrors")
        assert not any(window_errors.values()), window_errors
        acc = {
            engine: {
                "cold": cold,
                "entry": entry,
                "apk_extension": bool(modules.get(entry)),
                "apk_entry": pinned,
                "native_audio": args.native_audio,
                "module": modules.get(entry),
                "native_ready_signals": page.evaluate("events.filter(e=>e.op==='ready').length"),
                "apk_sha256": args.apk_sha256,
                "samples": samples,
                "face": face,
                "files": len(hits),
                "bytes": sum(hit_bytes.values()),
                "errors": len(errors),
                "window_errors": window_errors,
                "reopen": True,
                "notifications": True,
                "cycles": 5,
                "offline_resources": len(resources),
                "voice": voice,
            }
        }
        (labdir / f"browser-{engine}.json").write_text(json.dumps(acc, indent=1), "utf8")
    finally:
        if not page.is_closed() and page.evaluate("!!window.playback"):
            print(
                "audio counters",
                page.evaluate("""[playback.starts,playback.decodes,playback.stops,
                  playback.lip.includes(true),playback.ctx?.state]"""),
                site.count("voice"),
                flush=True,
            )
        print("browser result", engine, "errors", len(errors), "failed", failed[:3], flush=True)
        if not page.is_closed() and not (
            args.sync_only or args.surfaces or args.tour_probe or args.gathering_size or args.voice_draw
        ):
            page.screenshot(path=labdir / f"{engine}-last.png", timeout=5000)
        ctx.close()
        browser.close()
    assert not errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True)
    channel = parser.add_mutually_exclusive_group()
    channel.add_argument("--development-index", help="Expected unsigned development pack SHA-256")
    channel.add_argument("--release-base", type=Path, help="Rebuild and verify the official 2.1.0 inventory")
    parser.add_argument("--release-revision", help="Full release commit for --release-base")
    parser.add_argument(
        "--voice-draw", action="store_true", help="Public voice draw with the synthetic account"
    )
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--media", type=Path, required=True)
    parser.add_argument("--engine", choices=["chromium", "webkit"], required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--browser", default=None)
    parser.add_argument(
        "--native-audio", action="store_true", help="Check two exits with muted Chromium Web Audio"
    )
    parser.add_argument("--gathering-size", action="store_true", help="Narrow 320x700 gathering controls")
    parser.add_argument(
        "--menu", action="store_true", help="Guest navigation to line, letter and phone controls"
    )
    parser.add_argument(
        "--quality", action="store_true", help="DPR, first rendered Spine frame, visits and badges"
    )
    parser.add_argument("--baseline", action="store_true", help="Reproduce with the original build 6 on #141")
    parser.add_argument("--surfaces", action="store_true", help="First-login tutorial and current phone UI")
    parser.add_argument(
        "--tour-probe", choices=["web", "no-css", "app"], help="Record first and settled tutorial frames"
    )
    parser.add_argument(
        "--sync-only", action="store_true", help="Isolated synthetic account and cloud checks"
    )
    parser.add_argument(
        "--web-back-home", action="store_true", help="The supplied website handles root navigation"
    )
    parser.add_argument(
        "--invitation",
        choices=["standalone", "cloud"],
        help="Check the opt-in personal clock with a synthetic account",
    )
    args = parser.parse_args()
    if bool(args.release_revision) != bool(args.release_base) or (args.baseline and args.release_base):
        parser.error("use --release-base and --release-revision together for the 2.1.0 release")
    if args.release_base:
        args.release_base = args.release_base.resolve()
    if args.invitation:
        args.sync_only = True
    if args.native_audio and (args.engine != "chromium" or args.baseline):
        parser.error("--native-audio requires the current APK and Chromium")
    for name in ("apk", "reference", "media", "output"):
        setattr(args, name, getattr(args, name).resolve())
    args.output.mkdir(parents=True, exist_ok=True)
    if not (args.reference / "backend/snow_app").is_dir():
        raise ValueError("Use an isolated reference including the matching backend")
    sys.path.insert(0, str(args.reference))
    os.chdir(APP)
    logging.disable(logging.CRITICAL)
    for k in list(os.environ):
        if k.startswith(("PUBLIC_", "PROJECT_SNOW_", "QDRANT_", "SMTP_", "EMBEDDING_", "NEO4J_")):
            del os.environ[k]
    from playwright.sync_api import sync_playwright

    from mobile.personal import release_pack
    from mobile.personal.media import MEDIA_VERSIONS
    from mobile.personal.release import verify_pack
    from mobile.tests.preview import build, offline

    with (
        tempfile.TemporaryDirectory(dir=args.output, ignore_cleanup_errors=True) as td,
        zipfile.ZipFile(args.apk) as package,
    ):
        with args.apk.open("rb") as source:
            args.apk_sha256 = hashlib.file_digest(source, "sha256").hexdigest()
        if args.baseline:
            assert args.apk_sha256 == "60a2532d2d7f00823fe31db72d1866c7f75c4aafb67ef4e5bb86b7b3f6b8776c"
            inventory = json.loads(package.read("assets/pack.json"))
        else:
            resident = None
            if args.release_base:
                resident = release_pack.rebuild(args.release_base, args.release_revision)
            inventory = verify_pack(package, development_digest=args.development_index, resident=resident)
        options = {k: args.media / v for k, v in MEDIA_VERSIONS.items()}
        with sync_playwright() as play:
            sys.addaudithook(offline)
            site = build(Path(td), **options)
            import backend.snow_app.voice_draw.routes as routes

            assert Path(routes.__file__).resolve().is_relative_to(args.reference)
            site.serve(args.reference)
            with site.running():
                browsercase(site, play, args, package, inventory)


if __name__ == "__main__":
    try:
        main()
    except Exception as err:
        print(
            "error",
            type(err).__name__,
            [
                (Path(frame.filename).name, frame.lineno)
                for frame in traceback.extract_tb(err.__traceback__)[-12:]
            ],
            flush=True,
        )
        sys.exit(1)
