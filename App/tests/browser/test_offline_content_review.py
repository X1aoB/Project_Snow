"""Use a temporary reviewer with a synthetic swatch instead of the real media package."""

import json

from scripts import review_content_210 as review


def test_reading_copy_keeps_local_feedback_isolated_and_never_goes_online(monkeypatch, tmp_path, chrome):
    from backend.snow_app.character_appearance import MEDIA_VERSION

    swatch = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw=="
    monkeypatch.setattr(review, "portrait_data", lambda *_: swatch)
    copy = tmp_path / "reading.html"
    copy.write_text(review.render(review.collect(tmp_path / MEDIA_VERSION)), encoding="utf-8")
    context = chrome.new_context(offline=True, accept_downloads=True)
    try:
        page = context.new_page()
        remote, errors = [], []
        page.on("pageerror", lambda exc: errors.append(type(exc).__name__))
        page.on("request", lambda req: remote.append(req.method) if req.url.startswith("http") else None)
        page.goto(copy.as_uri())
        assert page.locator("#progressText").inner_text() == "0 / 264"
        page.locator("#zoom").click()
        page.keyboard.press("Escape")
        assert page.locator("#lightbox").is_hidden()
        page.locator('[data-value="revise"]').click()
        note = "这句待核对。<b>只显示文本</b>"
        page.locator("#note").fill(note)
        page.reload()
        assert page.locator("#note").input_value() == note
        page.locator('[data-tab="stories"]').click()
        page.get_by_role("button", name="星祈节").click()
        assert "12-25" in page.locator("#context").inner_text()
        assert page.locator("#note").input_value() == ""
        page.locator('[data-value="ok"]').click()
        assert page.locator("#progressText").inner_text() == "2 / 264"
        with page.expect_download() as download:
            page.locator("#export").click()
        content = json.loads(download.value.path().read_text(encoding="utf-8"))
        assert len(content["notes"]) == 2
        assert all("decision" not in row for row in content["notes"])
        page.evaluate("localStorage.clear()")
        page.reload()
        assert page.locator("#progressText").inner_text() == "0 / 264"
        page.locator("#file").set_input_files(download.value.path())
        page.wait_for_function("document.querySelector('#progress').value===2")
        assert page.locator("#note").input_value() == note
        page.locator("#file").set_input_files(
            {
                "name": "different.json",
                "mimeType": "application/json",
                "buffer": json.dumps(dict(content, edition="different")).encode(),
            }
        )
        page.locator('#status[data-alert="true"]').wait_for()
        assert page.locator("#progressText").inner_text() == "2 / 264"
        page.set_viewport_size({"width": 320, "height": 630})
        page.locator("#filter").select_option("note")
        assert page.locator("#mobilePerson option").count() == 1
        page.locator("#filter").select_option("all")
        page.locator("#forward").click()
        assert page.locator("#note").input_value() == ""
        assert page.evaluate("document.documentElement.scrollWidth") == 320
        page.locator('[data-tab="calendar"]').click()
        page.locator("#year").select_option("2030")
        assert page.locator("#terms time").count() == 24 and page.locator("#festivals time").count() == 10
        assert page.locator("#terms time").first.get_attribute("datetime").startswith("2030")
        assert not errors and not remote
    finally:
        context.close()
