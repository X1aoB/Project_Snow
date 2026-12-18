"""Optional statistics. Only a loopback stub ever receives the synthetic events."""
from urllib.parse import urlsplit

import pytest


@pytest.mark.parametrize("mode", ["disabled", "enabled", "unavailable"])
def test_statistics_bootstrap_and_consent(visitor, site, mode):
    me = visitor()
    me.scene_settled()
    page, modules, sent, external = me.page, [], [], []

    def record(request):
        url = urlsplit(request.url)
        if url.hostname != urlsplit(site.origin).hostname:
            external.append(request.resource_type)
        if url.path.startswith("/statistics/") and url.path.endswith(".mjs"):
            modules.append(url.path.split("/")[-1])

    def config(route):
        response = route.fetch()
        source = response.text()
        assert "enabled: false" in source
        route.fulfill(response=response, body=source.replace("enabled: false", "enabled: true")
                      .replace("https://stats.xiaob.dev/analytics/v1/events", "/stub-statistics"))

    def collect(route):
        sent.append(route.request.method)
        route.fulfill(status=204)

    page.on("request", record)
    page.route("**/stub-statistics", collect)
    if mode != "disabled":
        page.route("**/statistics/config.mjs", config)
    if mode == "unavailable":
        page.route("**/statistics/bootstrap.mjs", lambda route: route.abort())
    page.reload()
    me.scene_settled()
    me.run("host.go('page', 'about')")
    page.locator("#page-surface h1").wait_for()
    notice = page.locator("#snow-statistics-notice")
    assert not sent
    assert "start.mjs" in modules and "config.mjs" in modules
    if mode == "enabled":
        notice.wait_for()
        assert sorted(modules) == ["analytics.mjs", "bootstrap.mjs", "config.mjs", "start.mjs"]
        assert not me.run("return !!localStorage.getItem('snow.statistics.v1.project_snow.anonymous')")
        with page.expect_request("**/stub-statistics"):
            notice.get_by_role("button", name="允许访问统计").click()
        page.locator("#snow-statistics-settings").click()
        notice.get_by_role("button", name="关闭访问统计").click()
        assert sent == ["POST"]
        assert me.run("""return !localStorage.getItem('snow.statistics.v1.project_snow.anonymous')
            && Number(localStorage.getItem('snow.statistics.v1.project_snow.consent')) < 0""")
    else:
        assert not notice.count() and not sent
        assert ("bootstrap.mjs" in modules) == (mode == "unavailable")
        assert "analytics.mjs" not in modules
    assert not external and not site.spent
