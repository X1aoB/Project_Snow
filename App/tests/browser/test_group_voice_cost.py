"""The price explanation follows the same per-person eligibility as the voice button."""
import pytest

from tests.browser.site import FENNI
from tests.browser.test_preview_feedback import click, preview
from tests.browser.test_preview_voices import running_site  # noqa: F401


def setup(me, access):
    page = preview(me)
    me.until("return !!window.projectSnowVoice")
    # Let the guest home finish before injecting a local-only voice identity.
    # Otherwise a delayed home import can mistake that fixture for a server
    # login and try to load a private feed during this unrelated price test.
    me.until("""const c=host.state.config;
        return (!c.heim_circle?.enabled && !c.world_circle?.enabled) || !!host.circleHome""")
    # Synthetic, local state only. Keep the real player's runtime eligibility checks.
    ids = me.run("""const {state:s}=host, {id,access}=value;
        s.config.voice_draw.characters=[];
        const entry={kept:'fixture',paused:access==='paused',pending:access==='pending'};
        s.account={signed_in:access!=='signed-out', session_id:'fixture', account:{role:access==='ordinary'?'user':'admin'},
          voice_auto:{enabled:access==='on'},private_voice:{voices:{[id]:entry},
          expires_ms:Date.now()+(access==='expired'?-1:60000)}};
        if(access==='disabled') delete s.account.private_voice;
        return s.characters.map(c=>c.character_id).filter(cid=>cid!==id)""", {"id":FENNI,"access":access})
    return page, ids


def picker(me, ids, meet):
    me.run("void host.groups().composeGroup(value.ids,{gathering:value.meet})",{"ids":ids,"meet":meet})
    box=me.page.get_by_role("dialog",name="发起小聚" if meet else "新建群聊")
    box.wait_for()
    return box


def warning(me, box, meet, simulated=False):
    click(box,"开始小聚" if meet else "创建群聊")
    name=("多人小聚" if meet else "大群聊天")+("额度提示" if simulated else "会消耗更多额度")
    modal=me.page.get_by_role("dialog",name=name)
    modal.wait_for()
    return modal


@pytest.mark.parametrize("access", ["disabled","ordinary","signed-out","expired","paused","pending"])
def test_no_voice_cost_without_a_usable_entry(visitor,site,access):
    me=visitor(phone=True)
    page, ids=setup(me,access)
    assert not me.run("return projectSnowVoice.offered(value)",FENNI)
    for meet in [True,False]:
        box=picker(me,[FENNI,*ids[:3 if meet else 5]], meet)
        assert "最多调用" in box.inner_text()
        assert not any(s in box.inner_text() for s in ["语音","朗读","百炼"])
        dialog=warning(me,box,meet)
        text=dialog.inner_text()
        assert "模型" in text and "额度" in text and "继续" in text
        assert not any(s in text for s in ["语音","朗读","百炼"])
        click(dialog,"取消")
        click(box,"取消")
    assert not site.spent and not page.locator("dialog[open]").count()
    assert me.run("return !(await host.groups().client.store.state()).groups.length")


@pytest.mark.parametrize("access", ["on","off"])
@pytest.mark.parametrize("meet", [True,False])
def test_only_selected_voice_members_affect_the_explanation(visitor,site,access,meet):
    me=visitor(phone=meet)
    page, ids=setup(me,access)
    assert me.run("return projectSnowVoice.offered(value)",FENNI)
    box=picker(me,ids[:4 if meet else 6],meet)
    assert "朗读" not in box.inner_text()
    dialog=warning(me,box,meet)
    assert "朗读" not in dialog.inner_text()
    click(dialog,"取消")
    box.locator(f'.pick[data-id="{FENNI}"]').click()
    notice="已启用自动朗读" if access=="on" else "启用自动朗读后"
    assert notice in box.inner_text() and "合成语音还可能产生费用" in box.inner_text()
    dialog=warning(me,box,meet)
    assert notice in dialog.inner_text() and "合成语音还可能产生费用" in dialog.inner_text()
    click(dialog,"取消")
    me.run("host.state.account.private_voice.expires_ms=Date.now()-1")
    dialog=warning(me,box,meet)
    assert "朗读" not in dialog.inner_text()
    click(dialog,"取消")
    click(box,"取消")
    assert not site.spent and not page.locator("dialog[open]").count()


@pytest.mark.parametrize("meet", [True,False])
def test_simulated_review_keeps_the_threshold_and_confirmation(visitor,site,meet):
    me=visitor(phone=meet)
    page, ids=setup(me,"on")
    me.run("host.state.config.simulated_review=true")
    box=picker(me,[FENNI,*ids[:3 if meet else 5]],meet)
    assert "模拟" in box.inner_text() and "不计费" in box.inner_text()
    dialog=warning(me,box,meet,simulated=True)
    assert "不计费" in dialog.inner_text() and "真实线路" in dialog.inner_text()
    assert "自动朗读" not in dialog.inner_text()
    click(dialog,"取消")
    assert me.run("return !(await host.groups().client.store.state()).groups.length")
    assert not site.spent
    if not meet:
        dialog=warning(me,box,False,simulated=True)
        click(dialog,"继续")
        me.until("return host.groups().visible")
        assert me.run("return (await host.groups().client.store.state()).groups.length") == 1
        assert not site.spent
    else:
        click(box,"取消")
    assert not page.locator("dialog[open]").count()


def test_local_demo_and_untrusted_flag_have_distinct_copy(visitor):
    me=visitor()
    page,ids=setup(me,"on")
    me.run("Object.assign(host.state.config,{local_connected:false,simulated_review:true})")
    box=picker(me,[FENNI,*ids[:5]],False)
    dialog=warning(me,box,False)
    assert "不计费" not in dialog.inner_text()
    click(dialog,"取消")
    click(box,"取消")
    me.run("Object.assign(host.state,{credential:host.constants.LOCAL_DEMO_SESSION,model:'snow-local-demo'})")
    for meet in (True,False):
        box=picker(me,[FENNI,*ids[:5]],meet)
        assert "模拟" in box.inner_text() and "不计费" in box.inner_text()
        assert "自动朗读" not in box.inner_text() and "消耗更多额度" not in box.inner_text()
        click(box,"取消")
    assert not page.locator("dialog[open]").count()
