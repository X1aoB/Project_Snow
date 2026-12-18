"""Same account, separate browser databases. Exercise the real record adapters, without a cloud endpoint."""
from pathlib import Path
import json

from tests.browser.site import FENNI
from tests.browser.test_preview_feedback import preview, running_site  # noqa: F401


def adapter(me):
    page = preview(me)
    source = (Path(__file__).resolve().parents[2] / "public_frontend/ui/cloud.js").read_text(encoding="utf8")
    # Expose the private adapter for the test only. Keep both its read and apply paths intact.
    page.route("**/ui/cloud.js?records", lambda route: route.fulfill(
        content_type="text/javascript", body=source + "\nexport { localRecords };\n"))
    me.run("""const {localRecords} = await import('/ui/cloud.js?records');
        window.records = localRecords(host, null, () => {});""")
    return page


def test_continue_on_new_device_does_not_reopen_retired_memories(visitor):
    first, second = visitor(), visitor(phone=True)
    adapter(first)
    page = adapter(second)
    stream = f"thread:{FENNI}"
    days = first.run("""const original=Intl.DateTimeFormat.prototype.formatToParts;
        let offset=2;
        Intl.DateTimeFormat.prototype.formatToParts=function(date) {
          if (this.resolvedOptions().timeZone === 'Asia/Hong_Kong' && date instanceof Date)
            return original.call(this,new Date(date.valueOf()-offset*86400000));
          return original.call(this,date);
        };
        const keys=[], segments=[];
        for (offset=2;offset>=0;offset--) {
          if (offset<2) await host.openCharacter(host.state.characters.find(c=>c.character_id!==value).character_id);
          host.go('home');
          host.state.dayContinuityPreference=offset===1?'start_today':'continue_previous';
          await host.openCharacter(value);
          const t=host.currentThread();
          keys.push(t.localDayKey);
          segments.push(t.conversationSegmentId);
        }
        Intl.DateTimeFormat.prototype.formatToParts=original;
        const messages=keys.slice(0,2).map((day,i)=>host.normalizeMessage({
          id:'sample-'+i,characterId:value,conversationSegmentId:segments[i],createdAt:Date.parse(day),
          communicationChannel:'text',role:'assistant',status:'sent',source:'letter',content:'前情'+i}));
        const memories=keys.slice(0,2).flatMap((day,i)=>['g:','p:'].map(prefix=>({
          proof:'fixture',memory:{memory_id:prefix+i,occurred_at:day,
          segment_id:segments[i],kind:'shared_scene_event',value:'合成'}})));
        const thread=await host.storeGet('threads',value);
        await host.writeHistoryRows({threads:[{...thread,messageCount:messages.length}],messages,
            appState:[{key:'dialogue_context_v1:'+value,characterId:value,memories}]});
        return [keys,segments[0]!==segments[1],segments[1]===segments[2],thread.dayChoice,thread.memorySince]""", FENNI)
    assert len(set(days[0])) == 3 and days[1:] == [True, True, "continue_previous", days[0][1]]
    rows = first.run("return records.read(value)", stream)
    # A late D3 client receives the D3 thread and older notebook receipts in different pages.
    second.run("""for (const row of value.rows) await records.apply(value.stream,[row],{first:true})""",
               {"stream":stream, "rows":rows})
    def scene(route):
        data = route.request.post_data_json
        route.continue_(post_data=json.dumps({**data, "memory_candidates":[]}, ensure_ascii=False))

    page.route("**/public/v2/scene/action", scene)
    page.reload()
    second.started()
    second.until("return !host.busy() && host.state.writerOwned")
    assert second.run("return host.openCharacter(value)", FENNI)

    observed = []

    def capture(route):
        data = route.request.post_data_json
        observed.append(({r["memory"]["memory_id"] for r in data["memory_candidates"]},
                         [m["created_at"][:10] for m in data["chat"]["recent_history"] if m.get("origin") == "letter"]))
        # Only the client filter is under test. Dummy unsigned records never enter the server verifier.
        route.continue_(post_data=json.dumps({**data, "memory_candidates":[]}, ensure_ascii=False))

    page.route("**/public/v2/chat/stream", capture)
    with page.expect_request("**/public/v2/chat/stream", timeout=9000):
        second.say("今天呢？")
    second.until("return !host.busy()")
    assert len(observed) == 1 and observed[0][0] == {"g:1", "p:1"}
    assert observed[0][1] == [days[0][1]]
    assert second.run("return host.currentThread().memorySince") == days[0][1]


def test_invalid_cutoff_cannot_replace_a_valid_local_day(visitor):
    me = visitor()
    adapter(me)
    assert me.run("""const read=async()=> (await records.read(value)).find(r=>r.id==='thread')?.data;
        const apply=async data=>records.apply(value,[{id:'thread',data}],{first:false});
        const dates=['2024-02-29','2024-05-01',''];
        for(const day of dates){
          await apply({memorySince:day});
          if((await read()).memorySince!==day)return false;
          for(const bad of [null,{},'2024-02-30','2023-02-29','2024-09-31','2024-05-00','not-a-date','2025-01-01T00:00Z',undefined]){
            await apply({memorySince:bad});
            if((await read()).memorySince!==day)return false;
          }
        }
        return true""", f"thread:{FENNI}")
