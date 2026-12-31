"""Offline checks for the cold app-only entry. No Android package or internet required."""

import pytest

from scripts.fingerprint_public_frontend import ANDROID_LETTER_FALLBACK
from tests.browser.site import DOCUMENT_POLICY
from tests.browser.test_phone_lifecycle import APP

PACKED = {12: "/app.d5b4db52fe7918f4.js", 13: "/app.1f423f033ff39782.js"}


@pytest.mark.parametrize(
    "apk,late,cold,failed",
    [
        (12, False, True, True),
        (13, False, True, True),
        (13, True, True, True),
        (13, True, False, True),
        (13, False, True, False),
        (13, False, False, False),
    ],
)
def test_only_failed_installed_cold_page_uses_its_own_entry(chrome, apk, late, cold, failed):
    context = chrome.new_context(service_workers="block")
    visited, errors = [], []
    html = (
        "<!doctype html><body><script>" + ANDROID_LETTER_FALLBACK + "</script>"
        '<script type="module" src="/entry.js" id="snow-app-entry"></script></body>'
    )

    def serve(route):
        url = route.request.url
        visited.append(url)
        if url == APP + "/":
            route.fulfill(
                body=html, content_type="text/html", headers={"Content-Security-Policy": DOCUMENT_POLICY}
            )
        elif url == APP + "/entry.js":
            route.fulfill(status=403 if failed else 200, body="", content_type="text/javascript")
        elif url == APP + PACKED[apk]:
            route.fulfill(
                body="document.body.dataset.packed=String(++window.packed)", content_type="text/javascript"
            )
        else:
            route.abort()

    try:
        context.route("**/*", serve)
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(type(error).__name__))
        bridge = (
            "window.SnowPhone={letterWorker:"
            + str(cold).lower()
            + ", accountLetters:"
            + str(apk == 13).lower()
            + "};"
        )
        page.add_init_script(
            "window.packed=0;window.SnowNative={postMessage(){}};" + ("" if late else bridge)
        )
        page.goto(APP + "/")
        if late:
            assert page.evaluate("window.packed") == 0
            page.evaluate("() => {" + bridge + "}")
        page.evaluate("""async () => {
          for (let i=0; i<4; i++) dispatchEvent(new Event("snow:phone-sync"));
          await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        }""")
        if failed and cold:
            page.locator("body[data-packed]").wait_for(state="attached", timeout=3000)
        assert page.evaluate("window.packed") == int(failed and cold)
        assert visited == [APP + "/", APP + "/entry.js"] + ([APP + PACKED[apk]] if failed and cold else [])
        assert not errors
    finally:
        context.close()
