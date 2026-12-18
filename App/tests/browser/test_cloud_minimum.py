"""Verify the real compacted wire payload without logging any conversation or capability."""
from tests.browser.site import LIFU, MIYA
from tests.browser.test_account import SYNC, register, talk
from tests.browser.test_groups import say, settled, start_group


def test_cloud_minimizes_group_snapshot_and_scopes_private_links(visitor):
    me = visitor()
    register(me)
    me.run(SYNC)
    talk(me, LIFU, "合成记录")
    start_group(me, LIFU, MIYA)
    say(me, "合成群记录")
    settled(me, 1)
    me.scene_settled()
    result = me.run("""const [one,two] = value, owner = host.groups().client.store, read = owner.state.bind(owner);
      const roundId=crypto.randomUUID(), extra=crypto.randomUUID(), ticket = 'fixture.' + 'A'.repeat(43);
      owner.state = async (...args) => {
        const state = structuredClone(await read(...args));
        const record = state.records.find(item => item.operation === 'chat'), chat = record.snapshot.envelope.chat;
        Object.assign(chat, {participants:[two,one],speaker_links:{}, memories:[], group_name:'private',
          history:[{}], anonymous_results:[{}]});
        const malformed = structuredClone(record);
        malformed.requestId = roundId;
        malformed.snapshot.envelope.chat.members = [one, one];
        state.records.push(malformed);
        return state;
      };
      const messages = host.messagesOf, v2 = host.v2, checks = [];
      host.messagesOf = async id => {
        const list = await messages(id);
        for (const msg of list) Object.assign(msg, {source:'presence_arrival', encounter:true, dialogueLink:ticket});
        const reply = list.find(item => item.role === 'assistant');
        if (reply) list.push({...reply,id:extra,source:'chat', dialogueLink:'x'.repeat(725)+'.'+'Z'.repeat(43)});
        return list;
      };
      host.v2 = async (path,options) => {
        if (path === '/records/push') {
          const {records} = JSON.parse(options.body);
          for (const {id,data} of records) if (id.startsWith('r:')) {
            const c = data.snapshot.envelope.chat;
            if (['speaker_links','memories','history','group_name','anonymous_results','content_blocks'].some(k=>k in c)) return {bad:true};
            if (!c.members && !c.participants) checks.push('invalid roster removed');
            if (c.members?.join() === [one,two].join() && c.participants?.join() === [two,one].join()) checks.push('scope retained');
          } else if (id.startsWith('m:') && data.characterId === one && !data.requestSnapshot) {
            if (data.role === 'assistant' && data.source==='presence_arrival' && data.dialogueLink===ticket && data.encounter===true)
              checks.push('receipt');
            if (data.role === 'user' && !data.dialogueLink) checks.push('user');
            if (data.source==='chat' && !data.dialogueLink && !data.encounter) checks.push('malformed');
          }
          return {seq:1};
        }
        return v2(path, options);
      };
      const cloud = await import('/ui/cloud.js');
      const ok = await cloud.syncNow(host);
      return {ok,checks:checks.sort()};""", [LIFU, MIYA])
    assert result == {"ok": True, "checks": ["invalid roster removed", "malformed", "receipt", "scope retained", "user"]}
