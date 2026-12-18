import {capability,clone,completeRounds,chatSnapshot,summarySnapshot,MIN_SUMMARY_ROUNDS,freezeDaySnapshot,wire,pending,errorPhase,GroupAssembler,bytes,requestByteLimit} from './group-protocol.mjs';
import {memberContext} from './dialogue-history.mjs';
import {GroupStore} from './group-store.mjs';

export function witnessed(records, group, meeting) {
  const scope = meeting?.participants || group.members;
  return records.filter(record => {
    const chat = record.snapshot?.envelope?.chat;
    if (!chat || record.imported || record.membershipRevision !== group.membershipRevision) return false;
    if (meeting ? chat.gathering_id !== meeting.id : chat.communication_channel !== "text") return false;
    const audience = chat.participants || chat.members;
    return audience?.length === scope.length && scope.every(cid => audience.includes(cid));
  });
}

function safeError(value,fallback='invalid_response') {
  const code=typeof value?.code==='string'&&/^[a-z][a-z0-9_]{0,79}$/.test(value.code)?value.code:fallback;
  return Object.assign(Error(code),{retryAfterSeconds:Math.min(86400,Math.max(0,Number(value?.retry_after_seconds)||0)),
    usage:value?.usage && (Array.isArray(value.usage.calls) || value.usage.kind === "group_summary") ? value.usage : null});
}
export async function groupRequest(snapshot,{credential='',recovery=false,clockHeaders={}, fetcher=fetch,signal,onEvent=()=>{},timeoutMs=120000}={}) {
  const controller=new AbortController(),abort=()=>controller.abort();signal?.addEventListener('abort',abort,{once:true});
  if(signal?.aborted)controller.abort();let timer;
  const restartTimer=()=>{clearTimeout(timer);timer=setTimeout(abort,timeoutMs);};restartTimer();
  try {
    const body=wire(snapshot,credential,recovery);if(bytes(body)>requestByteLimit(snapshot.envelope.protocol))throw Error('request_too_large');
    const response=await fetcher(snapshot.endpoint,{method:'POST',credentials:'same-origin',signal:controller.signal,
      headers:{'Content-Type':'application/json',...(recovery?{'X-Snow-Recovery-Only':'1'}:clockHeaders)},body:JSON.stringify(body)});
    if(!response.ok){let payload;try{payload=await response.json();}catch{}throw safeError(payload?.detail,'request_failed');}
    if(snapshot.envelope.summary){
      const result=await response.json(),d=snapshot.envelope.summary;
      if(result.protocol!==snapshot.envelope.protocol||result.request_id!==d.request_id||result.group_id!==d.group_id
        ||typeof result.summary!=='string'||![...result.summary].length||[...result.summary].length>6000||result.summary_through_seq!==d.target_through_seq)throw Error('invalid_response');
      return result;
    }
    const reader=response.body?.getReader();if(!reader)throw Error('invalid_response');
    let buffer='',total=0;const decoder=new TextDecoder();
    try {
      while(true){
        const {value,done}=await reader.read();if(done)break;
        restartTimer();total+=value.length;if(total>(snapshot.envelope.protocol==='public-group-chat-v2'?2*1024*1024:131072))throw Error('invalid_response');
        buffer+=decoder.decode(value,{stream:true}).replace(/\r/g,'');let at;
        while((at=buffer.indexOf('\n\n'))>=0){
          const part=buffer.slice(0,at);buffer=buffer.slice(at+2);
          const lines=part.split('\n'),event=lines.find(l=>l.startsWith('event:'))?.slice(6).trim();
          if(!event)continue;
          let data;try{data=JSON.parse(lines.filter(l=>l.startsWith('data:')).map(l=>l.slice(5).trimStart()).join('\n'));}catch{throw Error('invalid_response');}
          if(event==='error')throw safeError(data);
          await onEvent(event,data);
          // The validated durable terminal is the result. Waiting for socket EOF
          // can turn an already committed response into a timeout/recovery state.
          if(event==='state')return data;
        }
      }
    }finally{await reader.cancel().catch(()=>{});reader.releaseLock();}
    throw Error('request_in_progress');
  }catch(error){
    if(controller.signal.aborted)throw Error('request_timeout');
    if(error instanceof TypeError)throw Error('network_error');throw error;
  }finally{clearTimeout(timer);signal?.removeEventListener('abort',abort);}
}

export class GroupClient {
  constructor(host,{store=null,fetcher=fetch,requestTimeoutMs=120000}={}) {
    this.host=host;this.fetcher=fetcher;this.requestTimeoutMs=requestTimeoutMs;this.listeners=new Set();this.active=null;this.unresolved=false;this.summaryTimer=null;
    this.summaryIntents=new Set();this.summaryGeneration=0;this.closed=false;this.stopRequests=new Set();
    this.store=store||new GroupStore({database:host.storageName?.('project-snow-public-groups'),indexedDB:host.persistent?.()===false?null:globalThis.indexedDB,isWriter:host.isWriter,onMemory:()=>host.notice('浏览器不让保存群记录，关掉页面就没有了。')});
    this.ready=this.initialize();
  }
  async initialize(){
    try {
      await this.store.ready;
      if(this.host.requirePersistent&&this.store.memory)throw Error('history_storage_required');
      if(this.host.isWriter())await this.writerChanged(true);
      await this.refresh();
    }catch(error){this.close();throw error;}
  }
  on(listener){this.listeners.add(listener);return()=>this.listeners.delete(listener);}
  emit(type,data,context) {
    for(const listener of this.listeners) {
      // A presentation callback cannot change the durable transport/accounting result.
      try { listener(type,data,context); }
      catch { this.host.notice?.('群里没有刷新出来，重新打开就能看到。'); }
    }
  }
  async refresh(record=null,{fromCloud=false}={}){
    // Only the active local round changes during a single-writer stream. Read
    // its rows by group, and fall back on any ownership or history boundary.
    const id=record?.snapshot?.envelope?.chat?.turn_style==='natural'&&record.groupId;
    const prior=this.lastState;
    let state=await this.store.state(id&&prior?id:null);
    if(id&&prior){
      const stable=prior===this.lastState&&this.host.isWriter()&&!state.meta?.clearPending&&
        state.meta?.writerFence===record.writerFence&&state.meta?.historyEpoch===record.historyEpoch&&
        prior.meta?.writerFence===record.writerFence&&prior.meta?.historyEpoch===record.historyEpoch&&
        state.groups.length===prior.groups.length;
      const known=stable&&new Map(prior.groups.map(group=>[group.groupId,group]));
      if(stable&&state.groups.every(group=>{
        const old=known.get(group.groupId);
        return old&&old.epoch===group.epoch&&(group.groupId===id||old.updatedAt===group.updatedAt);
      })){
        state.messages=[...prior.messages.filter(m=>m.groupId!==id),...state.messages].sort((a,b)=>a.seq-b.seq);
        state.records=[...prior.records.filter(r=>r.groupId!==id),...state.records];
      }else state=await this.store.state();
    }
    this.lastState=state;
    this.unresolved=state.records.some(pending);
    this.emit('change',state,{fromCloud});
    return state;
  }
  async writerChanged(owned){
    this.cancelSummary();this.active?.controller.abort();this.lastState=null;
    if(owned){await this.store.claimWriter();await this.store.finishClearAll(this.host.clearSingle);await this.deliverMemories();}
    else this.store.releaseWriter();
    this.emit('writer',owned);
  }
  async deliverMemories(requestId=null,groupId=null) {
    if(!this.host.rememberRound || this.host.feature?.('shared_memory')!==true || !this.host.isWriter())return;
    const state=await this.store.state(groupId);
    for(const record of state.records.filter(r=>r.pendingMemories&&(!requestId||requestId===r.requestId))){
      const group=state.groups.find(g=>g.groupId===record.groupId);
      if(group?.epoch!==record.groupEpoch || record.phase!=='committed')continue;
      try{await this.host.rememberRound(record,{member_memories:record.pendingMemories});await this.store.finishMemoryDelivery(record);}
      catch{this.host.notice('这一轮存好了，她们下次再记到手账里。');}
    }
  }
  pauseSummary(){clearTimeout(this.summaryTimer);this.summaryTimer=null;this.summaryGeneration++;}
  cancelSummary(){this.pauseSummary();this.summaryIntents.clear();}
  async send(groupId,input,followUp=null) {
    await this.ready;if(this.closed)throw Error('history_busy');this.pauseSummary();
    const round={};
    try {
    const caps=capability(this.host.capability());if(input.gathering?!caps.gathering:!caps.text)throw Error(input.gathering?'group_gathering_disabled':'group_chat_disabled');
    if(!this.host.isWriter()||this.active)throw Error('subject_generation_busy');
    round.done=this.host.withNetwork(async()=>{
      const state=await this.store.state(groupId),group=state.groups.find(g=>g.groupId===groupId);if(!group)throw Error('group_missing');
      if(input.revision!=null && input.revision!==group.membershipRevision)throw Error('membership_changed');
      if(followUp){
        const prior=followUp.record,saved=state.records.find(r=>r.requestId===prior.requestId);
        const matches=r=>r.groupId===groupId&&r.groupEpoch===group.epoch&&r.membershipRevision===group.membershipRevision&&
          r.writerFence===state.meta.writerFence&&r.historyEpoch===state.meta.historyEpoch;
        if(saved?.phase!=='committed'||saved.errorCode||saved.imported||!matches(saved)||!matches(prior)||
           Boolean(saved.stopped)!==followUp.stopped||
           group.nextRoundSeq!==prior.snapshot.envelope.chat.round_seq+1)return null;
      }
      if(this.host.approvedRoster?.(group,input.gathering?.participants)===false)return null;
      const context=this.host.context(group);if(!context.credential)throw Error('credential_invalid');
      const guardMeeting = () => {
        if(followUp&&(!followUp.current()||this.closed||this.store.fence!==followUp.record.writerFence||
           this.host.approvedRoster?.(group,input.gathering?.participants)===false))throw Error('record_session_changed');
        if (context.natural && (group.createdFromGathering || input.revision!=null && input.gathering) &&
            (!input.gathering || !this.host.liveGathering?.(groupId,input.gathering.id,input.gathering.participants))) throw Error('gathering_closed');
      };
      guardMeeting();
      context.v2 = context.v2 === true || this.host.capability()?.versions?.includes(2) === true;
      if(context.v2 && this.host.capability()?.dialogue_history)context.groupName=group.title;
      if(context.v2 && input.trigger!=="proactive" && !(input.trigger==="continue" && input.topic?.startsWith("刚结束"))) {
        if(this.host.historyForMember)await memberContext(this.host,group,input,context);
        else if(!input.opening && this.host.memoryContext)context.memories = await this.host.memoryContext(group,input);
      }
      const meeting=context.natural&&input.gathering;
      const records=context.v2?witnessed(state.records,group,input.gathering):state.records;
      const rounds=input.opening?[]:completeRounds(state.messages,records);
      const history=context.natural&&!meeting?rounds.filter(turn=>turn.communication_channel==='text'):rounds;
      const localGroup=input.gathering?{...group,summary:""}:group;
      const snapshot=await freezeDaySnapshot(chatSnapshot(localGroup,history,context,input));
      guardMeeting();
      if(input.reserveRound) await input.reserveRound(snapshot.envelope.chat.request_id);
      const record=await this.store.begin(snapshot, { voiceMembers: input.voiceMembers, revision:input.revision, ownsDraft:input.ownsDraft });
      try { guardMeeting(); }
      catch (error) {
        // The user left while IndexedDB was writing. No generation was submitted.
        const errorCode=error.message==='record_session_changed'?'record_session_changed':'gathering_closed';
        await this.store.commit(record,[],{phase:'failed',errorCode});
        await this.refresh();
        return null;
      }
      const result=await this.execute(record,false,context.credential,input.gathering?round:null);
      if(result&&result.disposition!=='stopped'&&input.trigger!=='proactive'&&!(context.natural&&group.createdFromGathering))this.scheduleSummary(groupId);return result;
    });
    return await round.done;
    } finally {
      if(this.finishingMeeting===round)this.finishingMeeting=null;
      this.armSummary();
    }
  }
  async recover(requestId) {
    await this.ready;if(this.closed||!this.host.isWriter()||this.active)throw Error('subject_generation_busy');
    return this.host.withNetwork(async()=>{
      const record=await this.store.adopt(requestId);
      if(!pending(record))return null;
      const result=await this.execute(record,true,'');
      if(result&&result.disposition!=='stopped'&&record.operation==='chat')this.scheduleSummary(record.groupId);
      return result;
    });
  }
  async stop(requestId,{forFollowUp=false}={}) {
    await this.ready;
    if(!this.host.isWriter()||this.closed)throw Error('history_busy');
    if(this.stopRequests.has(requestId))return;
    this.stopRequests.add(requestId);
    try{
      const saved=(await this.store.state()).records.find(r=>r.requestId===requestId);
      // IndexedDB can finish before memory delivery releases the active round.
      if(forFollowUp&&saved?.phase==='committed'&&!saved.stopped&&!saved.errorCode)return {alreadyCommitted:true};
      if(!saved||!pending(saved)||saved.snapshot?.envelope.protocol!=='public-group-chat-v2')return;
      const record=this.active?.record.requestId===requestId?this.active.record:await this.store.adopt(requestId);
      if(!pending(record))return;
      await this.refresh();
      const fetcher=this.fetcher;
      const response=await fetcher('/public/v2/group/chat/stop',{method:'POST',credentials:'same-origin',
        headers:{'Content-Type':'application/json'},body:JSON.stringify(wire(record.snapshot,'',true,this.host.capability()?.day_continuity === true)),
        signal:AbortSignal.timeout(this.requestTimeoutMs)});
      if(!response.ok){let payload;try{payload=await response.json();}catch{}throw safeError(payload?.detail,'request_failed');}
      const result=await response.json(),assembler=new GroupAssembler(record);
      const utterances=assembler.accept('state',result);
      const committed=await this.store.commit(record,utterances,{terminal:result});
      for(const utterance of committed.appended||[])this.emit('utterance',{record,utterance,live:false,perSpeaker:true});
      if(!result.in_progress)await this.deliverMemories(requestId);
      if(result.in_progress&&!this.active)return await this.recover(requestId);
      return result;
    }finally{this.stopRequests.delete(requestId);await this.refresh();}
  }
  async execute(record,recovery,credential,meeting=null) {
    const controller=new AbortController();this.active={record,controller,recovery};this.emit('pending',{record,recovery});
    try{
      await this.refresh(record);
      let result, delay=1000;
      do {
        const assembler=record.operation==='chat'?new GroupAssembler(record):null;
        result=await groupRequest(record.snapshot,{credential,recovery,fetcher:this.fetcher,signal:controller.signal,timeoutMs:this.requestTimeoutMs,
          clockHeaders:!recovery&&record.operation==='chat'?this.host.clockHeaders?.(record.snapshot.envelope.chat):{},
          onEvent:async(event,value)=>{
            const utterances=assembler.accept(event,value);
            if(event==='progress'){this.emit('progress',{record,phase:value.phase});return;}
            const terminal=event==='state'?value:null;
            const committed=await this.store.commit(record,utterances,{terminal,sequences:[...assembler.blocks.keys()]});
            // A completed meeting can still hold the network lock during memory delivery.
            if(meeting&&!recovery&&committed.applied&&committed.record?.phase==='committed'&&terminal?.disposition==='complete'&&!terminal.in_progress){
              meeting.record=record;
              this.finishingMeeting=meeting;
            }
            for(const utterance of committed.appended||[])this.emit('utterance',{record,utterance,live:!recovery&&!value.idempotent_replay,
              perSpeaker:value.delivery_version===2||Object.hasOwn(value,'block_count')});
            await this.refresh(record);
          }});
        if(result.in_progress===true){
          // The server may acknowledge a prefix on the original connection as well.
          // Every subsequent read uses the same snapshot, without generation credentials.
          if(!recovery){recovery=true;credential='';this.active.recovery=true;this.emit('pending',{record,recovery});}
          await new Promise(resolve=>setTimeout(resolve,delay));
          if(this.closed||!this.host.isWriter()||controller.signal.aborted)throw Error('request_in_progress');
          delay=Math.min(delay*2,5000);
        }
      }while(result.in_progress===true);
      if(record.operation==='summary')await this.store.commit(record,[],{terminal:result});
      else if(result.member_memories)await this.deliverMemories(record.requestId,record.groupId);
      this.emit('complete',{record,result,recovery});return result;
    }catch(error){
      const code=/^[a-z][a-z0-9_]{0,79}$/.test(error.message)?error.message:'network_error';
      try{await this.store.commit(record,[],{phase:errorPhase(code),errorCode:code,usage:error.usage});}catch{} // stale fence cannot write even an error
      this.emit('failure',{record,code,retryAfterSeconds:error.retryAfterSeconds||0});return null;
    }finally{if(this.active?.controller===controller)this.active=null;await this.refresh(record);}
  }
  scheduleSummary(groupId) {
    if(this.closed)return;
    // The just-committed state bounds the number of eligible rounds. No
    // background history read is needed if even that upper bound is too low.
    const group=this.lastState?.groups.find(item=>item.groupId===groupId);
    if(group && group.nextRoundSeq-1-group.summaryThroughSeq<MIN_SUMMARY_ROUNDS)return;
    this.summaryIntents.add(groupId);this.armSummary();
  }
  armSummary() {
    if(this.closed||this.summaryTimer!==null||!this.summaryIntents.size)return;
    this.summaryTimer=setTimeout(()=>{this.summaryTimer=null;void this.flushSummary();},1000);
  }
  async flushSummary() {
    const caps=capability(this.host.capability());
    if(this.closed||!this.host.isWriter()||!(caps.text||caps.gathering)){this.cancelSummary();return;}
    // Retain only an intent, not a request: idle reevaluation must rebuild the
    // target and still respect failed-target and unresolved-request guards.
    if(this.active||this.unresolved||this.host.busy()){this.armSummary();return;}
    const groupId=this.summaryIntents.values().next().value,generation=this.summaryGeneration;
    if(!groupId)return;
    try {
      await this.summarize(groupId,{scheduledGeneration:generation});
      if(generation===this.summaryGeneration)this.summaryIntents.delete(groupId);
    } catch(error) {
      if(generation!==this.summaryGeneration||this.closed)return;
      if(error.message!=='subject_generation_busy'){
        this.summaryIntents.delete(groupId);
        this.host.notice(error.message==='request_too_large'?'群里有一轮太长，这次没有整理前情，原文都在。':'群里的前情这次没有整理好，原文都在。');
      }
    } finally {if(generation===this.summaryGeneration)this.armSummary();}
  }
  async summarize(groupId,{retry=false,scheduledGeneration=null}={}) {
    const current=()=>!this.closed&&(scheduledGeneration===null||scheduledGeneration===this.summaryGeneration);
    const caps=capability(this.host.capability());if(!current()||!(caps.text||caps.gathering)||!this.host.isWriter()||this.active||this.unresolved||this.host.busy())return null;
    // A local threshold check can finish without a request. Keep its storage
    // read outside the network gate so an idle check never rejects a new chat.
    const state=await this.store.state(groupId),group=state.groups.find(g=>g.groupId===groupId);
    if(!group||!current()||this.host.approvedRoster?.(group)===false)return null;
    const context=this.host.context(group);if(!context.credential||context.natural&&group.createdFromGathering)return null;
    context.v2 = context.v2 === true || this.host.capability()?.versions?.includes(2) === true;
    const rounds=completeRounds(state.messages,context.v2?witnessed(state.records,group,null):state.records);
    const history=context.natural?rounds.filter(turn=>turn.communication_channel==='text'):rounds;
    const snapshot=summarySnapshot(group,history,state.records,context,{retry});
    if(!snapshot)return null;
    await freezeDaySnapshot(snapshot);
    return this.host.withNetwork(async()=>{
      if(!current())return null;
      const record=await this.store.begin(snapshot);
      await this.refresh();
      if(!current()){
        // The request was persisted but never sent. This is a confirmed local
        // rejection, not an unknown paid result and not permission to retry it.
        await this.store.commit(record,[],{phase:'failed',errorCode:'subject_generation_busy'});return null;
      }
      return this.execute(record,false,context.credential);
    });
  }
  async beginClearAll(){this.cancelSummary();this.active?.controller.abort();await this.store.beginClearAll();await this.refresh();}
  async finishClearAll(){await this.store.finishClearAll(this.host.clearSingle);await this.refresh();}
  close(){this.closed=true;this.lastState=null;this.cancelSummary();this.active?.controller.abort();this.store.close();this.listeners.clear();}
}
