"""Check the actual static mount in isolated browser replicas of both Android readers."""

import argparse
import hashlib
import json
import re
import socket
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ORIGIN = "https://appassets.androidplatform.net"
ENTRY = ORIGIN + "/official/"
MOBILE = Path(__file__).resolve().parents[1]
SOURCE = MOBILE / "android/app/src/release/java/com/projectsnow/mobile/OfficialPage.kt"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def wait(page, condition, deadline=7):
    end = time.monotonic() + deadline
    while time.monotonic() < end:
        if page.evaluate(condition):
            return True
        page.wait_for_timeout(75)
    return False


def read(args):
    root = args.assets
    manifest = json.loads((root / "mount.json").read_text("utf8"))
    full = (root / "site.sha256").read_bytes()
    old = (root / "android9.sha256").read_bytes()
    assert sha(full) == args.expected == manifest["siteSHA256"]
    assert sha(old) == args.android9
    # The build inventory retains the original packaging label. Actual access
    # is checked with cookie-free GETs, never inferred from that label.
    assert manifest["access"] in ("private", "public")
    rows = manifest["files"]
    film = {"site/media/film/" + name for name in ("720p.mp4", "1080p.mp4", "poster.webp")}
    has_film = len(rows) == 33
    groups = [(old, 15), (full, 33 if has_film else 30)]
    if has_film:
        assert {row["path"] for row in rows if row["path"].startswith("site/media/film/")} == film
        groups.append(((root / "android-stage.sha256").read_bytes(), 30))
    for checksum, expected in groups:
        names = dict(reversed(line.split()) for line in checksum.decode().splitlines())
        assert len(names) == expected
        included = [row for row in rows if row["android9"]] if expected == 15 else rows
        if expected == 30:
            included = [row for row in included if row["path"] not in film]
        assert {row["path"]: row["sha256"] for row in included} == names
    assets = {}
    for row in rows:
        # Browser-only videos and poster must never enter the WebView asset map.
        if row["path"] in film:
            assert has_film and not row["android9"]
            continue
        file = (root / row["path"]).resolve()
        assert file.is_relative_to((root / "site").resolve())
        data = file.read_bytes()
        assert len(data) == row["bytes"] <= 4 * 1024 * 1024 and sha(data) == row["sha256"]
        target = ENTRY + row["path"].removeprefix("site/").removesuffix("index.html")
        if row["android9"] or not args.legacy:
            assets[target] = (data, row["mime"].split(";")[0])
    assert len(assets) == (15 if args.legacy else 30)
    return assets


def run(args):
    assets = read(args)
    source = (args.old_reader if args.legacy or args.stage_only else SOURCE).read_text("utf8")
    csp = re.search(r'"Content-Security-Policy" to "([^"]+)"', source)[1]
    close = re.search(r'const val CLOSE_LAYER = """(.+?)"""', source, re.S)[1].strip()
    link = re.search(r'const val RETURN_LINK = """(.+?)"""', source, re.S)[1].strip()
    assert ("connect-src 'self'" in csp) != args.legacy
    ua = "Mozilla/5.0 (Linux; Android 17; wv) AppleWebKit/537.36 Mobile"
    if not args.legacy:
        ua += " " + re.search(r'const val CAPABILITY = "([^"]+)"', source)[1]
    output = args.output
    output.mkdir(parents=True, exist_ok=False)
    result = dict(
        engine=args.engine,
        legacy=args.legacy,
        stage_only=args.stage_only,
        sha=args.expected,
        csp=csp,
        allowed=len(assets),
        inventory_bytes=sum(len(data) for data, _ in assets.values()),
    )
    auth = False
    probe = False
    ok, denied, blocked, errors, returned = [], [], [], [], []
    with socket.socket() as guard, sync_playwright() as tools:
        # Unused loopback socket prevents WebKit's process from making real requests.
        guard.bind(("127.0.0.1", 0))
        chromium = args.engine == "chromium"
        opts = (
            dict(
                args=[
                    "--host-resolver-rules=MAP * ~NOTFOUND",
                    "--disable-background-networking",
                    "--disable-component-update",
                    "--disable-sync",
                    "--no-first-run",
                ]
            )
            if chromium
            else (dict(proxy={"server": f"http://127.0.0.1:{guard.getsockname()[1]}"}))
        )
        browser = getattr(tools, args.engine).launch(headless=True, executable_path=args.browser, **opts)
        ctx = browser.new_context(
            viewport={"width": 390, "height": 800},
            has_touch=True,
            is_mobile=True,
            user_agent=ua,
            service_workers="block",
            offline=chromium,
            locale="zh-CN",
            reduced_motion="reduce",
        )

        def route(h):
            req = h.request
            assert not (set(req.all_headers()) & {"cookie", "authorization", "proxy-authorization"})
            if req.url == ORIGIN + "/" and req.method == "GET" and req.is_navigation_request():
                returned.append(True)
                return h.fulfill(status=200, content_type="text/plain", body="returned")
            if (
                req.url not in assets
                or req.method != "GET"
                or not probe
                and req.is_navigation_request() != (req.url == ENTRY)
            ):
                blocked.append(True)
                return h.abort()
            headers = {
                "Content-Security-Policy": csp,
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "private, no-store",
            }
            if not auth:
                denied.append(req.url)
                # WebView has a plain-language error page for document failures.
                # Denied subresources always have an empty response body.
                fallback = "暂时无法载入官网，请检查网络后重试。"
                return h.fulfill(
                    status=403,
                    headers=headers,
                    content_type="text/plain; charset=UTF-8",
                    body=fallback if req.is_navigation_request() else "",
                )
            data, mime = assets[req.url]
            ok.append(req.url)
            return h.fulfill(status=200, headers=headers, content_type=mime, body=data)

        ctx.route("**/*", route)
        page = ctx.new_page()
        page.set_default_timeout(6500)
        page.on("pageerror", lambda error: errors.append(error.name))
        try:
            probe = True
            for url in assets:
                assert page.goto(url).status == 403
            assert not ok and set(denied) == set(assets)
            probe = False
            auth = True
            assert page.goto(ENTRY).status == 200
            page.evaluate(link)
            assert page.evaluate("!window.SnowNative && !window.SnowPhone && !document.cookie")
            assert page.locator("a[data-profile], a[target='_blank']").count() == 0
            assert not any("/stage" in url for url in ok)
            assert page.locator(".slogan").inner_text().replace("\n","") == "欢迎回家，分析员！"
            if (args.assets / "android-stage.sha256").exists():
                trailer = page.locator("#trailer-slot")
                assert "宣传片暂未发布" not in page.locator("body").inner_text()
                assert not page.locator("video, [src*='/media/film/'], [poster]").count()
                if args.legacy or args.stage_only:
                    assert not trailer.locator("a").count()
                    assert "snow.xiaob.dev/official/#trailer" in trailer.inner_text()
                    result["copyable_film_address"] = True
                else:
                    anchor = trailer.locator("a")
                    assert anchor.get_attribute("href") == "https://snow.xiaob.dev/official/#trailer"
                    assert anchor.get_attribute("rel") == "noreferrer" and not anchor.get_attribute("target")
                    # The real WebView client handles the navigation in its own Android tests.
                    anchor.evaluate("""a => a.addEventListener("click", event => {
                        event.preventDefault();
                        if (event.isTrusted) a.dataset.gesture = "yes";
                    }, { once: true })""")
                    anchor.tap()
                    assert anchor.get_attribute("data-gesture") == "yes"
                    result["trusted_film_tap"] = True
                page.screenshot(path=output / "official.png")
            page.locator("button[data-android]").first.tap()
            page.get_by_text("在应用内检查更新", exact=True).first.wait_for()
            assert page.evaluate(close) is True
            page.locator("dialog[open]").wait_for(state="detached")
            assert not any("/downloads/" in url for url in ok)
            result["native_update_guidance"] = True
            result["initial"] = len(set(ok))
            expected = 7 if args.legacy else 12
            assert (
                page.evaluate("document.querySelector('#gallery-slides').content.children.length") == expected
            )
            if not args.legacy:
                page.locator("#motion-toggle").tap()
                assert wait(page, "!!document.querySelector('script[src$=\"stage.js\"]')")
                capabilities = page.evaluate("""() => ({
                    webgl:!!document.createElement('canvas').getContext('webgl'),
                    crypto:!!window.crypto?.subtle,
                    decode:!!(window.createImageBitmap||window.ImageDecoder)
                })""")
                result["capabilities"] = capabilities
                if all(capabilities.values()):
                    assert wait(page, "!!document.querySelector('#character-stage[data-ready=true]')", 15)
                    roster = []
                    for _ in range(3):
                        previous = page.locator("#character-stage").get_attribute("data-character")
                        assert previous in ("mia", "tess", "fenny")
                        roster.append(previous)
                        assert page.locator(".stage-arrow").count() == 0
                        assert wait(
                            page,
                            "document.querySelector('#character-stage').dataset.character !== "
                            + json.dumps(previous),
                            40,
                        )
                    assert len(set(roster)) == 3
                    result["roster"] = roster
                    page.screenshot(path=output / "stage.png")
                else:
                    assert page.locator("[data-stage-still]").is_visible()
                    result["static_fallback"] = True
            page.locator("#nav-toggle").tap()
            assert page.evaluate(close) is True
            page.locator("#site-nav.open").wait_for(state="detached")
            assert page.evaluate(close) is False
            page.locator("#gallery-open").scroll_into_view_if_needed()
            # A later server denial must not turn into a broken image.
            # Wait past the site's three-second carousel cadence.
            assert wait(page, "!document.querySelector('#gallery-open').disabled")
            auth = False
            page.locator("#gallery-open").press("End")
            page.locator("#gallery[data-image-state=error]").wait_for()
            page.locator("#shot-feedback").wait_for(state="visible")
            assert page.locator("#gallery-open").is_disabled()
            first_denied = denied[-1]
            assert first_denied not in ok
            total = denied.count(first_denied)
            page.wait_for_timeout(3200)
            assert denied.count(first_denied) == total
            retry = page.locator("#shot-feedback button[data-image-retry]")
            retry.tap()
            page.locator("#gallery[data-image-state=error]").wait_for()
            assert denied.count(first_denied) == total + 1
            auth = True
            retry.tap()
            page.locator("#gallery[data-image-state=ready]").wait_for()
            assert wait(page, "!document.querySelector('#gallery-open').disabled")
            assert first_denied in ok
            result["denied_in_document"] = result["explicit_retry_recovered"] = True
            shots = set()
            for _ in range(expected * 2):
                assert wait(page, "!document.querySelector('#gallery-open').disabled")
                page.locator("#gallery-open").tap()
                assert wait(
                    page,
                    """() => {
                   const img=document.querySelector('#large-shot');
                   return document.querySelector('dialog[open]') && img.complete && img.naturalWidth>0;
                }""",
                )
                shots.add(page.locator("#large-shot").get_attribute("src"))
                assert page.evaluate(close) is True
                page.locator("dialog[open]").wait_for(state="detached")
                if len(shots) == expected:
                    break
                page.locator("#gallery-open").press("ArrowRight")
            result["gallery"] = len(shots)
            assert len(shots) == expected
            first = page.locator(".questions details").first
            assert first.evaluate("el=>el.open")
            first.locator("summary").tap()
            assert wait(page, "!document.querySelector('.questions details').open")
            first.locator("summary").tap()
            assert wait(page, "document.querySelector('.questions details').open")
            page.locator("button[data-web]").first.tap()
            page.wait_for_url(ORIGIN + "/")
            assert returned == [True]
            auth = False
            assert page.goto(ENTRY).status == 403
            assert not blocked and not errors
            result["passed"] = True
        finally:
            result.update(
                loaded=len(set(ok)),
                denied_on_server_error=len(set(denied)),
                blocked=len(blocked),
                errors=errors,
                returned=len(returned),
            )
            (output / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), "utf8")
            browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("assets", "output", "browser", "old_reader"):
        parser.add_argument("--" + key, type=Path, required=True)
    for key in ("engine", "expected", "android9"):
        parser.add_argument("--" + key, required=True)
    readers = parser.add_mutually_exclusive_group()
    readers.add_argument("--legacy", action="store_true")
    readers.add_argument("--stage-only", action="store_true")
    run(parser.parse_args())
