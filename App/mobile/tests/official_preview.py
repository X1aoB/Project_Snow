"""Hermetic smoke test for the official reader using the actual approved site assets."""

import argparse
import hashlib
import json
import re
from pathlib import Path

from playwright.sync_api import sync_playwright

READER = "https://appassets.androidplatform.net"
ENTRY = READER + "/official/"
POLICY = (
    Path(__file__).resolve().parents[1]
    / "android/app/src/release/java/com/projectsnow/mobile/OfficialPage.kt"
)


def check(args):
    source = POLICY.read_text("utf8")

    def js(name):
        return re.search(rf'const val {name} = """(.+?)"""', source, re.S)[1].strip()

    csp = re.search(r'"Content-Security-Policy" to "([^"]+)"', source)[1]
    files = {}
    checksum = (args.assets / "site.sha256").read_bytes()
    assert hashlib.sha256(checksum).hexdigest() == args.expected
    for line in checksum.decode().splitlines():
        digest, relative = line.split()
        path = (args.assets / relative).resolve()
        assert path.is_relative_to((args.assets / "site").resolve())
        data = path.read_bytes()
        assert hashlib.sha256(data).hexdigest() == digest
        route = ENTRY + ("" if path.name == "index.html" else relative.removeprefix("site/"))
        files[route] = (
            data,
            {
                ".js": "text/javascript",
                ".html": "text/html",
                ".css": "text/css",
                ".webp": "image/webp",
                ".png": "image/png",
            }[path.suffix],
        )
    assert len(files) == 15
    args.output.mkdir(parents=True, exist_ok=False)
    with sync_playwright() as tools:
        browser = getattr(tools, args.engine).launch(headless=True, executable_path=args.browser)
        ctx = browser.new_context(
            user_agent="Mozilla/5.0 (Linux; Android 15; wv) AppleWebKit/537.36 Mobile",
            viewport={"width": 360, "height": 730},
            is_mobile=True,
            has_touch=True,
            locale="zh-CN",
            service_workers="block",
        )
        ctx.set_default_timeout(5500)
        allowed = False
        requests = []
        returns = []
        blocked = []
        errors = []

        def isolated(route):
            request = route.request
            if request.url == READER + "/" and request.method == "GET" and request.is_navigation_request():
                returns.append(True)
                return route.fulfill(status=200, content_type="text/plain", body="returned")
            if request.url not in files or request.method != "GET":
                blocked.append(True)
                return route.abort()
            assert "cookie" not in request.all_headers()
            if not allowed:
                return route.fulfill(status=403, content_type="text/plain", body="denied")
            requests.append(request.url)
            data, mime = files[request.url]
            return route.fulfill(
                status=200,
                body=data,
                content_type=mime,
                headers={
                    "Content-Security-Policy": csp,
                    "Cache-Control": "private, no-store",
                    "Referrer-Policy": "no-referrer",
                },
            )

        ctx.route("**/*", isolated)
        page = ctx.new_page()
        page.on("pageerror", lambda e: errors.append(e.name))
        for url in files:
            assert page.goto(url).status == 403
            assert page.locator("body").inner_text() == "denied" and not requests
        allowed = True
        assert page.goto(ENTRY).status == 200
        initial = len(set(requests))
        page.evaluate(js("RETURN_LINK"))
        assert page.evaluate("!window.SnowNative&&!window.SnowPhone&&!document.cookie")
        page.locator("#nav-toggle").tap()
        page.wait_for_selector("#site-nav.open")
        assert page.evaluate(js("CLOSE_LAYER")) is True
        page.wait_for_selector("#site-nav.open", state="detached")
        assert page.evaluate(js("CLOSE_LAYER")) is False
        page.locator("[data-android]").tap()
        page.wait_for_selector("dialog#access[open]")
        assert "检查更新" in page.locator("dialog#access").inner_text()
        assert page.evaluate(js("CLOSE_LAYER")) is True
        page.wait_for_selector("dialog#access[open]", state="detached")
        page.evaluate("document.querySelector('button[data-web]').click()")
        page.wait_for_timeout(140)
        assert not returns
        assert page.evaluate(js("CLOSE_LAYER")) is True
        page.wait_for_selector("dialog#access[open]", state="detached")
        page.screenshot(path=args.output / "preview.png")
        slides = page.locator("#gallery [data-slide]")
        assert slides.count() == 7
        decoded = {}
        for button in slides.all():
            key = button.get_attribute("data-slide")
            button.tap()
            page.wait_for_function(
                """key=>{
              const image=document.querySelector("#shot");
              return image.src.endsWith("/"+key+".webp") && image.complete && image.naturalWidth>0;
            }""",
                arg=key,
            )
            page.locator("#gallery-open").tap()
            page.locator("dialog[open] #large-shot").wait_for()
            page.wait_for_function("""()=>{
              const big=document.querySelector("#large-shot"), thumb=document.querySelector("#shot");
              return big.complete && big.naturalWidth>0 && big.src===thumb.src;
            }""")
            decoded[key] = page.locator("#large-shot").evaluate("img=>[img.naturalWidth,img.naturalHeight]")
            assert page.evaluate(js("CLOSE_LAYER")) is True
            page.wait_for_selector("dialog[open]", state="detached")
        # An engine need not request the page icon. Decode it explicitly to
        # exercise the fifteenth allowlisted resource on all engines.
        assert page.evaluate("""async()=>{
          const icon = new Image();
          icon.src = document.querySelector("link[rel=icon]").href;
          await icon.decode();
          return icon.naturalWidth > 0;
        }""")
        assert set(files) == set(requests)
        page.locator("button[data-web]").tap()
        page.wait_for_url(READER + "/")
        assert len(returns) == 1
        assert not errors and not blocked
        outcome = dict(
            engine=args.engine,
            renderer="Playwright replica of WebView route policy",
            file_list_sha256=args.expected,
            approved_assets=len(files),
            initial_assets=initial,
            loaded_assets=len(set(requests)),
            guest_denied_assets=len(files),
            gallery_images=decoded,
            guest_denied=True,
            gesture_returns=1,
            untrusted_returns=0,
            privileged_bridge=False,
            menu_first=True,
            modal_first=True,
            android_native_guidance=True,
            errors=errors,
        )
        (args.output / "result.json").write_text(json.dumps(outcome, indent=2), "utf8")
        print(json.dumps(outcome))
        ctx.close()
        browser.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--assets", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--expected", required=True)
    p.add_argument("--browser", required=True)
    p.add_argument("--engine", choices=["chromium", "webkit"], required=True)
    check(p.parse_args())
