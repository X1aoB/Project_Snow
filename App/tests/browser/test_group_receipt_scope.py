"""Two Chrome tabs share a temporary group DB. All speech stays in memory."""
from uuid import uuid4


OPEN = """
    const {GroupClient}=await import('/modules/group-client.mjs');
    const {newGroup,chatSnapshot,CHAT,SUMMARY}=await import('/modules/group-protocol.mjs');
    const members=['000000000001','000000000002'];
    const context={provider:'synthetic',model:'synthetic',credential:'synthetic',local_day_key:'2026-12-06',state_package:'synthetic'};
    const input={blocks:[{type:'message',text:'fixture'}]}, calls=[];
    const client=new GroupClient({
        isWriter:()=>true, storageName:()=>value, requirePersistent:true, busy:()=>false,
        capability:()=>({protocol:CHAT,summary_protocol:SUMMARY,enabled:true,gathering_enabled:true}),
        context:()=>({...context}), withNetwork:fn=>fn(), notice(){}
    },{fetcher:async(_,options)=>{
        const {chat}=JSON.parse(options.body), meeting=!!chat.gathering_id;
        calls.push([options.headers['X-Snow-Recovery-Only']==='1', 'credential' in chat]);
        const result={protocol:CHAT, request_id:chat.request_id,group_id:chat.group_id,
            communication_channel:chat.communication_channel,disposition:'complete',usage:{provider_calls:1},
            utterances:[{utterance_index:0,character_id:members[0],content_blocks:[
                {type:meeting?'speech':'message',text:'fixture'}],
                ...(meeting?{performance:{expression_state:'neutral',stage_motion:'none'}}:{})}]};
        return new Response('event: state\\ndata: '+JSON.stringify(result)+'\\n\\n');
    }});
    await client.ready;
    window.fixture={client,calls,input,store:client.store,context,chatSnapshot,members,newGroup};
    return !!client.store.db && !client.store.memory;
"""


def test_interrupted_writer_cannot_replace_a_receipt_and_the_next_tab_can_use_other_sessions(visitor, site):
    me = visitor()
    me.scene_settled()
    name = "group-handoff-" + str(uuid4())
    assert me.run(OPEN, name)
    group_id, other_id, request_id = me.run("""
        const {store,chatSnapshot,members,context,newGroup}=fixture;
        const first=await store.create(newGroup(members,id=>id));
        const other=await store.create(newGroup(members,id=>id));
        const snapshot=chatSnapshot(first,[],context,{
            gathering:{id:crypto.randomUUID(),participants:members},blocks:[{type:'speech',text:'fixture'}]});
        fixture.old=await store.begin(snapshot);
        await store.saveDraft(first.groupId,'in_person',{text:'unsent'});
        return [first.groupId,other.groupId,fixture.old.requestId];
    """)
    next_tab = me.open()
    next_tab.wait_for_load_state("networkidle")
    assert me.run(OPEN, name, next_tab)
    assert me.run("""
        try {await fixture.store.commit(fixture.old,[],{phase:'failed',errorCode:'generation_validation'});}
        catch(error){return error.message==='history_busy';}
        return false;
    """)
    result = me.run("""
        const [first,other,requestId]=value, {client,store,input,calls}=fixture;
        const pending=client.lastState.records.find(r=>r.requestId===requestId);
        const meeting=pending.snapshot.envelope.chat.gathering_id;
        const visible=client.pendingChat(first,meeting)?.requestId===requestId && !client.pendingChat(first);
        await client.send(other,input);
        await client.send(first,input);
        await client.recover(requestId);
        await client.recover(requestId);
        const state=await store.state(first);
        return {visible,calls,unresolved:client.unresolved,rounds:state.messages.map(row=>row.roundSeq),
            saved:(await store.exportBackup()).messages.length,
            draft:state.groups.find(g=>g.groupId===first).drafts.in_person.text==='unsent'};
    """, [group_id, other_id, request_id], next_tab)
    assert result == dict(visible=True, calls=[[False, True], [False, True], [True, False]], unresolved=False,
                          rounds=[1, 1, 2, 2], saved=6, draft=True)
    next_tab.reload()
    me.started(next_tab)
    next_tab.wait_for_load_state("networkidle")
    assert me.run(OPEN, name, next_tab)
    assert me.run("""return !fixture.client.unresolved && !fixture.calls.length &&
        (await fixture.store.exportBackup()).messages.length===6""", page=next_tab)
    me.run("fixture.client.close()", page=next_tab)
    me.run("fixture.client.close()")
    assert not site.spent
