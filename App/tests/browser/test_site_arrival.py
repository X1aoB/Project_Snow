"""The default site exercises real arrival persistence with an offline model."""
from tests.browser.site import FENNI


def test_default_site_counts_and_saves_one_synthetic_arrival(visitor, site):
    me = visitor()
    me.scene_settled()
    me.connect()
    with me.page.expect_response("**/public/v2/presence/arrival") as response:
        assert me.run("return host.visitCharacter(value)", FENNI)
    assert response.value.status == 200
    result = response.value.json()
    assert not result.get("terminal_error") and result.get("reaction")
    assert site.count("arrival") == 1
    assert not site.count("chat") and not site.count("voice")
    saved = """return host.currentThread()?.messages.filter(m=>m.source==='presence_arrival'
        && m.requestId===value && m.status==='sent').length === 1"""
    assert me.run(saved, result["arrival_id"])
    me.scene_settled()
    me.page.reload()
    me.scene_settled()
    assert me.run(saved, result["arrival_id"])
    assert site.count("arrival") == 1
