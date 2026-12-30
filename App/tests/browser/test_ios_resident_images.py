"""Real page modules, the injected document-start code and an offline WK message port."""
import base64
import json
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest

APP = Path(__file__).resolve().parents[2]
ORIGIN = "https://snow.xiaob.dev"


@pytest.fixture
def resident(chrome, site):
    # Use the actual bridge's exact top-level origin check. There is no external
    # transport. Every page request is fulfilled or stopped with the browser offline.
    icon = (APP / "frontend/shared/brand/xiaoji-icon-16.png").read_bytes()
    errors, requests = [], []
    ctx = chrome.new_context(offline=True, service_workers="block", viewport={"width": 390, "height": 750})
    ctx.set_default_timeout(10000)
    ctx.add_init_script("""
      localStorage.setItem('project-snow-public:welcome:2','seen');
      localStorage.setItem('project-snow-public:tour:1','done');
      const png = """ + json.dumps(base64.b64encode(icon).decode()) + """;
      window.probe = {paths:[], events:[], release:null, png};
      window.webkit = {messageHandlers:{projectSnowIOS:{async postMessage({action,args}){
        if (action === "export") {
          probe.events.push(args.op);
          if (args.op === "begin") return '1e591c41-48a9-4cf6-871c-861a1dbc600b';
          if (args.op === "write") return true;
          if (args.op === "finish") return new Promise(done => probe.picker = done);
          return null;
        }
        if(action !== "asset") return null;
        const path = args.path;
        probe.paths.push(path);
        if(path.includes('/missing')) return null;
        if(path.includes('/slow')) await new Promise(done => probe.release = done);
        return {mime:'image/png', base64:png};
      }}}};
    """ + (APP / "ios/Resources/WebBridge.js").read_text("utf-8"))
    with httpx.Client(trust_env=False, follow_redirects=False) as local:
        def serve(route):
            url = urlsplit(route.request.url)
            if url.scheme != "https" or url.netloc != "snow.xiaob.dev" or route.request.method != "GET":
                route.abort()
                return
            if url.path.startswith(("/media/test/", "/wardrobe/test/")):
                requests.append(url.path)
                route.fulfill(body=icon, content_type="image/png")
                return
            answer = local.get(site.origin + url.path + ("?" + url.query if url.query else ""))
            content = answer.content
            if url.path == "/public/v1/characters":
                payload = answer.json()
                for index, actor in enumerate(payload["characters"]):
                    src = f"/media/test/{index}.png"
                    actor["avatar"] = {"src": src, "thumbnail_src": ORIGIN + src}
                content = json.dumps(payload).encode()
            route.fulfill(status=answer.status_code, body=content,
                          content_type=answer.headers.get("content-type", "application/octet-stream"))

        ctx.route("**/*", serve)
        page = ctx.new_page()
        page.on("pageerror", lambda e: errors.append(type(e).__name__))
        try:
            page.goto(ORIGIN + "/#home")
            page.locator(".spotlight").first.wait_for()
            yield page, requests
        finally:
            ctx.close()
    assert not errors


@pytest.mark.parametrize("reply", ["saved", "cancelled", "failed"])
def test_export_waits_for_picker_and_never_downloads_another_copy(resident, reply):
    page, _ = resident
    downloads = []
    page.on("download", lambda _: downloads.append(True))
    page.evaluate("""async () => {
        const {saveFile} = await import('/ui/parts.js');
        const file = new Blob(['x'.repeat(8200)], {type:'text/plain'});
        probe.answer = saveFile(file, '记录.txt').then(result => probe.result = result);
    }""")
    page.wait_for_function("!!probe.picker")
    assert page.evaluate("probe.events") == ["begin", "write", "write", "finish"]
    assert page.evaluate("probe.result === undefined")
    result = page.evaluate("reply => {probe.picker(reply);return probe.answer;}", reply)
    assert result == ("saved" if reply == "saved" else False)
    assert not downloads


def test_system_sharing_is_distinct_from_saving_a_file_and_never_accepts_text(resident):
    page, _ = resident
    downloads = []
    page.on("download", lambda _: downloads.append(True))
    for is_card in [True, False]:
        page.evaluate("""async card => {
            const {saveFile} = await import('/ui/parts.js');
            probe.picker = null;
            const data = Uint8Array.from(atob(probe.png), ch => ch.charCodeAt(0));
            const file = card ? new Blob([data], {type:'image/png'})
                              : new Blob(['fixture'], {type:'text/plain'});
            probe.answer = saveFile(file, card ? '卡片.png' : '记录.txt');
        }""", is_card)
        page.wait_for_function("!!probe.picker")
        result = page.evaluate("() => {probe.picker('shared');return probe.answer;}")
        assert result == ("shared" if is_card else False)
    assert not downloads


def test_home_picture_markup_and_visible_contacts_read_the_bundle(resident):
    page, requests = resident
    page.wait_for_function("probe.paths.some(path => path.startsWith('/media/test/'))")
    page.wait_for_function("""Array.from(document.querySelectorAll('.spotlight img'))
        .some(img => img.src.startsWith('data:image/png;') && img.naturalWidth === 16)""")
    assert requests == []
    page.evaluate("location.hash = '#list'")
    page.wait_for_function("""Array.from(document.querySelectorAll('#character-list img[data-contact-src]'))
        .some(img => img.src.startsWith('data:image/png;') && img.naturalWidth === 16)""")
    assert requests == []


def test_native_reads_are_lazy_shared_and_cannot_overwrite_a_new_selection(resident):
    page, requests = resident
    page.evaluate("""async () => {
        const {h} = await import('/ui/dom.js');
        const {setImage} = await import('/modules/native-ios.mjs');
        const frame=h('div',{hidden:true});
        const lazy=h('img',{src:'/wardrobe/test/lazy.png',loading:'lazy',alt:''});
        frame.append(lazy);
        document.body.prepend(frame);
        const a=h('img',{}), b=h('img',{}), c=h('img',{});
        const jobs=[a,b,c].map(img=>setImage(img,'/media/test/slow.png'));
        Object.assign(probe,{frame, lazy, a, b, c, setImage, jobs});
    }""")
    page.wait_for_function("!!probe.release")
    assert not page.evaluate(
        "probe.lazy.hasAttribute('src') || probe.paths.includes('/wardrobe/test/lazy.png')")
    page.evaluate("""async () => {
        const {a,b,c,setImage,frame}=probe;
        setImage(a,'/wardrobe/test/missing.png');
        setImage(c,null);
        probe.release();
        await Promise.all(probe.jobs);
        frame.hidden=false;
        frame.scrollIntoView();
    }""")
    page.wait_for_function("[probe.lazy,probe.a,probe.b].every(img=>img.naturalWidth===16)")
    assert page.evaluate("""probe.a.getAttribute('src')==='/wardrobe/test/missing.png' &&
        probe.b.src.startsWith('data:image/png;') && !probe.c.hasAttribute('src') &&
        probe.lazy.src.startsWith('data:image/png;') &&
        probe.paths.filter(path=>path==='/media/test/slow.png').length===1""")
    assert requests == ["/wardrobe/test/missing.png"]
