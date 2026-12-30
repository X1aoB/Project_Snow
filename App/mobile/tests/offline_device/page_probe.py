"""Check a synthetic WebView export offline, with optional numeric-loopback redirect tests."""

import json
import mimetypes
import sys
import threading
import traceback
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from playwright.sync_api import sync_playwright

SIGNED = "https://snow.xiaob.dev"
MAPPED = "loopback" in sys.argv[4:]
FOLDER = Path(sys.argv[1]).resolve()
LETTER_CHALLENGE = str(uuid4())


@contextmanager
def origin_for_probe(redirects, hits):
    if not MAPPED or "redirect" not in sys.argv[4:]:
        yield "http://127.0.0.1:31922" if MAPPED else SIGNED
        return

    # WebKit does not implement Playwright's route.fulfill(307). Use a
    # disposable loopback endpoint containing no app files or credentials.
    class Redirect(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            empty = (
                not self.headers.get("Transfer-Encoding") and self.headers.get("Content-Length", "0") == "0"
            )
            private = any(
                s.lower().startswith("x-snow") or s.lower() in {"authorization", "cookie"}
                for s in self.headers
            )
            if self.path == "/public/v2/letters/hosted" and empty and not private:
                redirects.append(self.command)
                self.send_response(307)
                self.send_header("Location", "/__redirect_denied")
            else:
                hits.append(self.command)
                self.send_response(403)
            self.send_header("Cache-Control", "private, no-store")
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_POST = do_GET

    with HTTPServer(("127.0.0.1", 0), Redirect) as http:
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{http.server_port}"
        finally:
            http.shutdown()
            thread.join(timeout=3)


def run():
    redirects, hits = [], []
    with origin_for_probe(redirects, hits) as ORIGIN, sync_playwright() as play:
        kind = sys.argv[3]
        options = (
            {
                "args": [
                    "--host-resolver-rules=MAP * ~NOTFOUND",
                    "--disable-background-networking",
                    "--disable-sync",
                    "--disable-component-update",
                    "--disable-default-apps",
                ]
            }
            if kind == "chromium"
            else {}
        )
        browser = getattr(play, kind).launch(executable_path=sys.argv[2], **options)
        ctx = browser.new_context(
            offline=not MAPPED,
            service_workers="block",
            viewport={"width": 390, "height": 844},
            is_mobile=True,
            has_touch=True,
        )
        seen, signals, calls, errors, refused = set(), [], [], [], []

        def request_seen(request):
            if request.url == ORIGIN + "/__redirect_denied":
                hits.append(request.method)

        ctx.on("request", request_seen)

        def respond(route):
            req = route.request
            address = urlsplit(req.url)
            name = address.path
            if "redirect" in sys.argv[4:] and req.url == ORIGIN + "/public/v2/letters/hosted":
                # This leg is reached only by the test transport. It must
                # contain neither a payload nor any of the API headers.
                assert req.post_data is None and not any(
                    x.startswith("x-snow") or x in {"cookie", "authorization"} for x in req.headers
                )
                if MAPPED:
                    return route.continue_()
                redirects.append(req.method)
                route.fulfill(
                    status=307,
                    headers={"Location": ORIGIN + "/__redirect_denied", "Cache-Control": "no-store"},
                )
                return
            if req.method != "GET" or req.url != ORIGIN + name:
                route.abort()
                return
            path = FOLDER / "resident" / name[1:]
            if name == "/":
                path = FOLDER / "fixture.html"
            if name == "/__snow_android/13/phone.css":
                path = FOLDER / "phone.css"
            if not path.resolve().is_relative_to(FOLDER) or not path.is_file():
                refused.append(Path(name).suffix)
                route.abort()
                return
            mime = {
                ".html": "text/html; charset=utf-8",
                ".js": "text/javascript",
                ".mjs": "text/javascript",
                ".css": "text/css",
            }
            data = path.read_bytes()
            if MAPPED and path.suffix in {".js", ".mjs", ".html"}:
                data = data.replace(SIGNED.encode(), ORIGIN.encode())
            route.fulfill(
                content_type=mime.get(
                    path.suffix, mimetypes.guess_type(path)[0] or "application/octet-stream"
                ),
                body=data,
            )
            seen.add(name)

        ctx.route("**/*", respond)
        page = ctx.new_page()

        def error(err):
            f = err.stack.splitlines()[1:3]
            errors.append(
                [err.name, len(err.stack), [str(s).split(":")[-2:] for s in f if ".js:" in s or ".mjs:" in s]]
            )

        page.on("pageerror", error)
        tap = {}
        outcomes = []

        def observe(message):
            if message.startswith(("QA:", "STEP:", "STATE:")):
                signals.append(message)
            else:
                op = json.loads(message)["op"]
                if op == "phoneLetterResult":
                    outcomes.append(json.loads(message)["args"]["status"])
                if op == "phoneScope":
                    tap["owner"] = json.loads(message)["args"]["owner"]
                if op == "phoneMessage" and "handoff" in sys.argv[4:]:
                    row = json.loads(message)["args"]
                    tap["room"] = row["room"]
                    assert row.get("letterPlanId") and row.get("bubbles") == 3
                calls.append(op)

        page.expose_function("reportToDevice", observe)
        phone = (
            (FOLDER / "letter.js")
            .read_text("utf-8")
            .replace("__LETTER_CHALLENGE__", LETTER_CHALLENGE)
            .replace("__LETTER_MODE__", "live")
        )
        device = """window.SnowNative={postMessage(s){window.reportToDevice(s)}};
            Object.defineProperty(navigator,"onLine",{value:true});
            window.currentPlan = null;
            addEventListener("snow:phone-letter-plan",e=>window.currentPlan=e.detail);
        """
        phone = phone.replace(SIGNED, ORIGIN)
        phone_js = (FOLDER / "phone.js").read_text("utf-8").replace(SIGNED, ORIGIN)
        transport = "\nwindow.qaTransport=fetch.bind(window);\n" if "redirect" in sys.argv[4:] else "\n"
        if "redirect" in sys.argv[4:]:
            # The business module binds fetch during import. Decorate only
            # the installed synthetic transport before that binding occurs.
            # Never forward identity headers or a request body.
            transport += """{
                const raw=window.fetch;
                window.qaUnhandled=0;
                addEventListener("unhandledrejection",()=>{window.qaUnhandled++});
                Object.defineProperty(window, "fetch", {
                    configurable:true, get:()=>raw,
                    set: mock=>Object.defineProperty(window,"fetch",{
                        configurable:true,writable:true,value:(input, init={})=>{
                            const path=new URL(input.url||input,location.href).pathname;
                            if (path==='/public/v2/letters/hosted' && (init.method||input.method)==='POST') {
                                window.qaPolicy=init.redirect;
                                return window.qaTransport('/public/v2/letters/hosted',{
                                    method:'POST',credentials:'omit',redirect:init.redirect
                                }).catch(e=>{window.qaRejected=true; throw e;});
                            }
                            return mock(input,init);
                        }
                    })
                });
            }"""
        if "invalid-zone" in sys.argv[4:]:
            # Controlled bad Intl result in this isolated negative case only.
            transport += """{
                const real=Intl.DateTimeFormat.prototype.resolvedOptions;
                Intl.DateTimeFormat.prototype.resolvedOptions=function(...args){
                    return {...real.apply(this,args),timeZone:"+00:00"};
                };
            }"""
        page.add_init_script(device + phone + transport + phone_js)
        try:
            page.goto(ORIGIN + "/", wait_until="domcontentloaded")
            if "hosted" in sys.argv[4:]:
                direct = page.locator(".terminal-links [data-tour=line]")
                direct.wait_for(timeout=12000)
                assert "STEP:host_granted" not in signals
                direct.tap(timeout=4000)
                if "invalid-zone" in sys.argv[4:]:
                    page.get_by_text("未能确认本机时区", exact=False).first.wait_for(timeout=7500)
                    page.get_by_role("button", name="重新检查", exact=True).tap(timeout=3000)
                    assert not set(signals).intersection(
                        {"STEP:live_status", "STEP:host_granted", "QA:synthetic_once"}
                    )
                    assert not page.get_by_role("button", name="允许 2 小时", exact=True).is_visible()
                    print("PASS: invalid time zone blocked before status transport")
                    return
                zone_known = page.evaluate("""()=>
                    /^[a-zA-Z0-9_+/-]{1,80}$/.test(new Intl.DateTimeFormat().resolvedOptions().timeZone||'')
                """)
                assert zone_known
                print("Host time zone accepted by H9 grammar", zone_known)
                start = page.get_by_role("button", name="允许 2 小时", exact=True)
                start.wait_for(timeout=8000)
                box = page.locator("dialog[open]")
                start.tap(timeout=3500)
                assert (
                    "每封来信调用一次模型" in box.inner_text(timeout=4500)
                    and "不自动续期" in box.inner_text()
                )
                if "notice" in sys.argv[4:]:
                    dest = Path(sys.argv[sys.argv.index("notice") + 1])
                    dest.mkdir(parents=True, exist_ok=False)
                    box.screenshot(path=dest / "notice.png")
                box.get_by_role("button", name="先不开").tap(timeout=4500)
                box.wait_for(state="detached", timeout=4000)
                assert "STEP:host_granted" not in signals

                def allow():
                    start.tap(timeout=5000)
                    box.get_by_role("button", name="确认费用并允许").tap(timeout=5000)
                    stop.wait_for(timeout=5000)

                stop = page.get_by_role("button", name="停止授权", exact=True)
                if "redirect" in sys.argv[4:]:
                    start.tap(timeout=5000)
                    box.get_by_role("button", name="确认费用并允许").tap(timeout=5000)
                    for _ in range(50):
                        if page.evaluate("window.qaRejected===true"):
                            break
                        page.wait_for_timeout(100)
                    assert page.evaluate("window.qaRejected===true && window.qaPolicy==='error'")
                    assert "STEP:host_granted" not in signals and not stop.is_visible()
                    assert redirects == ["POST"] and not hits
                    page.get_by_text("未确认服务器状态", exact=False).first.wait_for(timeout=6000)
                    assert page.evaluate("window.qaUnhandled===0")
                    print("Rejected redirect shown to user; no unhandled promise rejection")
                    worker = ctx.new_page()
                    worker.add_init_script(
                        device + phone.replace('const worker = "live"', 'const worker = "cold"') + transport
                    )
                    worker.expose_function("reportToDevice", observe)
                    worker.goto(ORIGIN + "/", wait_until="domcontentloaded")
                    assert worker.evaluate("""async () => {
                        if (!window.SnowPhone?.letterWorker) return false;
                        try {
                            await window.qaTransport('/public/v2/letters/hosted',
                                {credentials:'omit',method:'GET',redirect:'follow'});
                            return false;
                        } catch { return true; }
                    }""")
                    assert redirects == ["POST", "GET"] and not hits
                    assert worker.evaluate("window.qaUnhandled===0")
                    print("PASS: 307 consent POST and isolated GET, redirects followed", len(hits))
                    return
                allow()
                assert signals.count("STEP:host_granted") == 1
                assert page.evaluate(
                    "!JSON.stringify([localStorage,sessionStorage]).includes('synthetic-memory')"
                )
                if "revoke" in sys.argv[4:]:
                    stop.tap(timeout=4000)
                    start.wait_for(timeout=5000)
                    assert signals.count("STEP:host_revoked") == 1
                    assert "QA:synthetic_once" not in signals
                    assert page.evaluate("localStorage.getItem('qa-host-at')===null")
                    print("Explicit consent, cancellation and revocation pass")
                    return
                page.locator(".tabs [data-tab=home]").tap(timeout=4000)
            for _ in range(240):
                if "QA:plan" in signals or "QA:failed" in signals:
                    break
                page.wait_for_timeout(100)
            assert "QA:plan" in signals
            assert "phoneScope" in calls and "phoneLetterReady" in calls
            if "two" in sys.argv[4:]:
                before = page.evaluate("() => window.currentPlan")
                assert page.evaluate("() => window.currentPlan.at-Date.now()>360000")
                page.get_by_role("button", name="改为 120 秒").tap(timeout=4000)
                for _ in range(60):
                    if page.evaluate("() => window.currentPlan.at-Date.now()<121000"):
                        break
                    page.wait_for_timeout(100)
                assert "QA:two_minutes" in signals
                assert page.evaluate(
                    """p => window.currentPlan.planId===p.planId &&
                    window.currentPlan.at < p.at && window.currentPlan.at-Date.now()>100000 &&
                    window.currentPlan.at-Date.now()<121000""",
                    before,
                )
                print("Same plan moved to 120s by explicit user control", flush=True)
            if "six" in sys.argv[4:]:
                before = page.evaluate("() => window.currentPlan")
                page.get_by_role("button", name="改为 6 分钟").tap(timeout=5000)
                for _ in range(50):
                    if page.evaluate("() => window.currentPlan.at !== " + str(before["at"])):
                        break
                    page.wait_for_timeout(100)
                assert page.evaluate(
                    """p => window.currentPlan.planId===p.planId && window.currentPlan.at < p.at &&
                    window.currentPlan.at-Date.now()>340000 && window.currentPlan.at-Date.now()<361000""",
                    before,
                )
            if "hold" in sys.argv[4:]:
                page.get_by_role("button", name="归还时持锁 10 秒").tap(timeout=5000)
                assert "STEP:hold_enabled" in signals
            home = None
            if "cold" in sys.argv[4:] or "handoff" in sys.argv[4:]:
                if "handoff" in sys.argv[4:]:
                    home = page
                    assert page.evaluate(
                        """key=>{
                        const p=window.currentPlan;
                        SnowPhone.pause();
                        return p.recoverable && SnowPhone.handoffLetter(key,p.planId,p.at);
                    }""",
                        LETTER_CHALLENGE,
                    )
                    for _ in range(60):
                        if "phoneLetterReleased" in calls:
                            break
                        page.wait_for_timeout(100)
                    assert calls.count("phoneLetterReleased") == 1
                    print("Main relinquished lock", signals[-6:])
                else:
                    page.close()
                signals.clear()
                calls.clear()
                page = ctx.new_page()
                page.on("pageerror", error)
                page.expose_function("reportToDevice", observe)
                page.add_init_script(device + phone.replace('const worker = "live"', 'const worker = "cold"'))
                page.goto(ORIGIN + "/", wait_until="domcontentloaded")
                for _ in range(160):
                    if "QA:plan" in signals or "QA:failed" in signals:
                        break
                    page.wait_for_timeout(100)
                assert "QA:cold" in signals and "QA:plan" in signals
                assert "phoneScope" in calls and "phoneLetterReady" in calls
            if "expired" in sys.argv[4:]:
                assert page.evaluate("Number(localStorage.getItem('qa-host-at'))>Date.now()")
                page.evaluate("localStorage.setItem('qa-host-at','1')")
            assert page.evaluate(
                """key=>{const plan=window.currentPlan;SnowPhone.pause?.();
                const time=Date.now.bind(Date); const offset=plan.at-time()+1;Date.now=()=>time()+offset;
                return SnowPhone.checkLetter(key, plan.planId,plan.at,Date.now()+240000)}""",
                LETTER_CHALLENGE,
            )
            if "expired" in sys.argv[4:]:
                for _ in range(100):
                    if outcomes:
                        break
                    page.wait_for_timeout(100)
                assert outcomes in (["unavailable"], ["skipped"], ["expired"])
                assert "QA:synthetic_once" not in signals and "phoneMessage" not in calls
                assert "STEP:worker_status" in signals and "STEP:host_granted" not in signals
                print("PASS: expired permission stopped before synthetic provider", outcomes)
                return
            for _ in range(200):
                if "QA:result" in signals and "QA:readback_committed" in signals:
                    break
                page.wait_for_timeout(100)
            assert "QA:readback_committed" in signals and signals.count("QA:synthetic_once") == 1
            assert signals.index("STEP:letter_write_ok") < signals.index("STEP:letter_tx_commit")
            assert signals.index("STEP:letter_tx_commit") < signals.index("QA:message")
            assert "phoneMessage" in calls and "phoneLetterResult" in calls
            assert calls.index("phoneMessage") < len(calls) - 2
            assert calls[-2:] == ["phoneLetterPlan", "phoneLetterResult"]
            assert "QA:unexpected_attempt" not in signals
            if home:
                peer = None
                peer_steps = []
                if "peer" in sys.argv[4:]:
                    # A second copy of the actual app owns the same Web Lock.
                    # No stubbed storage, lock, BroadcastChannel or takeover.
                    peer = ctx.new_page()
                    peer.on("pageerror", error)
                    peer.expose_function(
                        "reportToDevice",
                        lambda raw: peer_steps.append(raw) if raw.startswith(("STEP:", "QA:")) else None,
                    )
                    peer.add_init_script(device + phone + transport + phone_js)
                    peer.goto(ORIGIN + "/", wait_until="domcontentloaded")
                    for _ in range(120):
                        if "STEP:writer_acquired" in peer_steps and "STEP:writable" in peer_steps:
                            break
                        peer.wait_for_timeout(100)
                    assert "STEP:writer_acquired" in peer_steps and "STEP:writable" in peer_steps
                    assert "QA:synthetic_once" not in peer_steps and "QA:unexpected_attempt" not in peer_steps
                    home.bring_to_front()
                page.close()
                quick = "tap" in sys.argv[4:]
                delayed = "delayed" in sys.argv[4:]
                if "contended" in sys.argv[4:]:
                    # Hold the real writer for 9.5 s, past H1's 8 s timeout.
                    # This is a stress case, not evidence of natural contention.
                    home.evaluate("""() => new Promise(held => {
                        navigator.locks.request('project-snow-public:writer:v1',async () => {
                            held(true);
                            await new Promise(release => setTimeout(release,9500));
                        });
                    })""")
                    print("Controlled writer contention (9500ms)", flush=True)

                def open_room():
                    home.evaluate("({room,owner})=>SnowPhone.open('thread',room,owner,false)", tap)

                if quick:
                    open_room()
                    if "twice" in sys.argv[4:]:
                        open_room()
                home.evaluate("key=>{SnowPhone.returnLetter(key);SnowPhone.resume();}", LETTER_CHALLENGE)
                if "reenter" in sys.argv[4:]:
                    for _ in range(60):
                        if "STEP:restore_requested" in signals and "STEP:hold_start" in signals:
                            break
                        home.wait_for_timeout(100)
                    assert "STEP:restore_requested" in signals and "STEP:hold_end" not in signals
                    home.evaluate("SnowPhone.pause()")
                    for _ in range(40):
                        if "STEP:restore_abort" in signals:
                            break
                        home.wait_for_timeout(100)
                    assert "STEP:restore_abort" in signals
                    assert not home.evaluate("location.hash==='#chat'")
                    home.evaluate("key=>{SnowPhone.returnLetter(key);SnowPhone.resume();}", LETTER_CHALLENGE)
                    open_room()
                    print("Paused during restore; lock wait cancelled, tapped on reentry")
                if "h10" in sys.argv[4:]:
                    banner = home.locator("#tab-session-banner")
                    assert (
                        banner.locator("span").text_content() == "暂时只读，正在恢复或另一个标签页正在使用。"
                    )
                    if peer or "hold" in sys.argv[4:]:
                        banner.wait_for(state="visible", timeout=13750)
                        assert not home.evaluate("location.hash==='#chat'")
                        assert "phoneRead" not in calls
                        assert home.evaluate("""async () => {
                            const locks=await navigator.locks.query(), name='project-snow-public:writer:v1';
                            return locks.held.filter(x=>x.name===name).length===1 &&
                                locks.pending.filter(x=>x.name===name).length===1;
                        }""")
                        print("H10 warning visible with one holder and one pending writer")
                    if peer:
                        button = banner.locator("#take-over-session")
                        assert button.is_visible() and button.is_enabled()
                        if "banner" in sys.argv[4:]:
                            folder = Path(sys.argv[sys.argv.index("banner") + 1])
                            folder.mkdir(exist_ok=False, parents=True)
                            banner.screenshot(path=folder / "banner.png")
                        if "takeover" in sys.argv[4:]:
                            button.tap(timeout=4200)
                            peer.locator("#tab-session-banner").wait_for(state="visible", timeout=8000)
                            banner.wait_for(state="hidden", timeout=7000)
                            # Manual takeover supersedes the pending open. The
                            # old notification must not navigate or mark read.
                            assert "STEP:restore_abort" in signals
                            assert not home.evaluate("location.hash==='#chat'")
                            assert "phoneRead" not in calls
                            assert "QA:synthetic_once" not in peer_steps
                            assert home.evaluate("""async () => {
                                const locks=await navigator.locks.query();
                                const name='project-snow-public:writer:v1';
                                return locks.held.filter(x=>x.name===name).length===1 &&
                                    !locks.pending.some(x=>x.name===name);
                            }""")
                            print("Manual takeover moved ownership and retired the old notification")
                            open_room()
                        else:
                            assert "STEP:readonly" not in peer_steps
                            print("Closing the other page voluntarily")
                        peer.close()
                if not quick:
                    for _ in range(90):
                        if home.evaluate("Number(document.querySelector('.tab-dot')?.textContent)===3"):
                            break
                        home.wait_for_timeout(100)
                    assert home.evaluate("Number(document.querySelector('.tab-dot')?.textContent)===3")
                    print("Main returned and loaded 3 unread")
                    if delayed:
                        open_room()
                if quick or delayed:
                    last = None
                    for i in range(220):
                        snapshot = home.evaluate("""() => ({
                            chat:location.hash === '#chat',
                            busy:!!document.querySelector('#tab-session-banner:not([hidden])'),
                            messages:[1,2,3].filter(n=>document.body.innerText.includes('第'+n+'段')).length,
                            unread:Number(document.querySelector('.tab-dot:not([hidden])')?.textContent||0),
                            edit:!!document.querySelector('textarea:not([disabled])')
                        })""")
                        if (
                            "hold" in sys.argv[4:]
                            and "STEP:hold_start" in signals
                            and "STEP:hold_end" not in signals
                        ):
                            # H6 warns after 8s while it continues waiting for the writer.
                            # Never display a stale room, even during that warning.
                            assert not snapshot["chat"] and snapshot["messages"] == 0
                        if snapshot != last:
                            print("Tap", "early" if quick else "delayed", i, snapshot, flush=True)
                            last = snapshot
                        if (
                            snapshot["messages"] == 3
                            and not snapshot["busy"]
                            and snapshot["chat"]
                            and not snapshot["unread"]
                        ):
                            break
                        home.wait_for_timeout(100)
                    assert snapshot["messages"] == 3 and snapshot["chat"] and not snapshot["busy"]
                    assert snapshot["unread"] == 0
                    if "hold" in sys.argv[4:]:
                        assert signals.index("STEP:hold_start") < signals.index("STEP:hold_end")
                        assert signals.index("STEP:hold_end") < signals.index("STEP:restore_acquired")
                        if "reenter" in sys.argv[4:]:
                            assert signals.count("STEP:restore_abort") == 1
                            assert signals.count("STEP:restore_requested") == 2
                            assert signals.count("STEP:restore_acquired") == 1
                        else:
                            assert "STEP:restore_abort" not in signals
                        if "STEP:readonly" in signals:
                            assert signals.index("STEP:readonly") < signals.index("STEP:writable")
                            assert signals.index("STEP:restore_acquired") < signals.index("STEP:writable")
                            print("8s warning automatically cleared after grant")
                    if "read" in sys.argv[4:]:
                        for _ in range(40):
                            if "phoneRead" in calls:
                                break
                            home.wait_for_timeout(100)
                        assert "phoneRead" in calls and "STEP:read_receipt" in signals
                        assert outcomes == ["delivered"] and calls.count("phoneMessage") == 1
                        print("Single delivery and acknowledged read", calls.count("phoneRead"))
                assert signals.count("QA:synthetic_once") == 1
                assert "QA:unexpected_attempt" not in signals
                assert not errors
            print("PASS")
        finally:
            print("Mapped", MAPPED, "Files", len(seen), "denied", len(refused), "errors", errors[:3])
            print("Bridge", calls[:38])
            print("Signals", signals[:80])
            browser.close()


if __name__ == "__main__":
    try:
        run()
    except Exception as error:
        print(
            type(error).__name__,
            [(Path(f.filename).name, f.lineno) for f in traceback.extract_tb(error.__traceback__)[-8:]],
        )
        sys.exit(1)
