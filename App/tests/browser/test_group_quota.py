"""No background reservation or room creation before a large-roster acknowledgement."""
import pytest

from tests.browser.test_groups import say, settled
from tests.browser.test_preview_feedback import click, preview, running_site  # noqa: F401


def roster(me, count):
    return me.run("return host.state.characters.slice(0, value).map(c => c.character_id)", count)


@pytest.mark.parametrize("meet,count,warning", [(True, 3, False), (True, 4, True),
                                                  (False, 5, False), (False, 6, True)])
def test_quota_before_room_and_first_spend(visitor, site, meet, count, warning):
    me = visitor(phone=meet)
    page = preview(me)
    me.run("void host.groups().composeGroup(value.ids, {gathering:value.meet})",
           {"ids": roster(me, count), "meet": meet})
    form = page.get_by_role("dialog", name="发起小聚" if meet else "新建群聊")
    confirm = page.get_by_role("dialog", name="多人小聚会消耗更多额度" if meet else "大群聊天会消耗更多额度")
    button = "开始小聚" if meet else "创建群聊"
    if warning:
        click(form, button)
        confirm.get_by_text(f"已选 {count} 位角色", exact=False).wait_for()
        click(confirm, "取消")
        confirm.wait_for(state="detached")
        assert me.run("return !(await host.groups().client.store.state()).groups.length")
        assert not site.spent
    click(form, button)
    if warning:
        click(confirm, "继续")
    form.wait_for(state="detached")
    me.until("return host.groups().visible")
    if not meet:
        say(me, "测试")
    settled(me, 1)
    assert not confirm.count()
    assert me.run("""const s = await host.groups().client.store.state();
        return s.records.length === 1 && s.groups[0].members.length === value""", count)


def test_restored_group_keeps_draft_and_skips_background_until_acknowledged(visitor):
    me = visitor(phone=True)
    page = preview(me)
    me.run("void host.groups().composeGroup(value)", roster(me, 6))
    click(page.get_by_role("dialog", name="新建群聊"), "创建群聊")
    confirm = page.get_by_role("dialog", name="大群聊天会消耗更多额度")
    click(confirm, "继续")
    me.until("return host.groups().visible")
    page.reload()
    me.started()
    # The roster can be ready before first-screen loading takes the network lock.
    me.scene_settled()
    me.until("return host.groups() && !host.busy()")
    assert me.run("""const state = await host.groups().client.store.state();
        return host.openGroup(state.groups[0].groupId)""")
    me.until("return host.groups().visible && !host.busy()")
    assert me.run("""const client = host.groups().client, state = await client.store.state();
        let reserved = false;
        const group = state.groups[0];
        if (host.groups().selectedId !== group.groupId) return false;
        await client.send(group.groupId, { trigger:'proactive', blocks:[], reserveRound() { reserved = true; } });
        return !reserved && !(await client.store.state()).records.length""")
    say(me, "测试")
    click(confirm, "取消")
    confirm.wait_for(state="detached")
    assert page.locator(".group-composer textarea[aria-label]").first.input_value() == "测试"
    assert me.run("return !(await host.groups().client.store.state()).records.length")
    say(me, "测试")
    click(confirm, "继续")
    settled(me, 1)
    assert me.run("return (await host.groups().client.store.state()).records.length") == 1
