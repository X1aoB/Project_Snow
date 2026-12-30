import {CHAT_V2,capability,clone,completeRounds,chatSnapshot,summarySnapshot,MIN_SUMMARY_ROUNDS,freezeDaySnapshot,wire,pending,errorPhase,GroupAssembler,bytes,requestByteLimit} from './group-protocol.mjs';
import {memberContext} from './dialogue-history.mjs';
import {GroupStore,pendingChat} from './group-store.mjs';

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

function safeError(value,fallback='invalid_response',expectedId) {
  if(expectedId && value?.request_id && value.request_id!==expectedId)return Error('invalid_response');
  const code=typeof value?.code==='string'&&/^[a-z][a-z0-9_]{0,79}$/.test(value.code)?value.code:fallback;
  return Object.assign(Error(code),{retryAfterSeconds:Math.min(86400,Math.max(0,Number(value?.retry_after_seconds)||0)),
    receipt: Boolean(expectedId && value?.request_id===expectedId &&
      ['generation_validation','provider'].includes(value.stage)),
    usage:value?.usage && (Array.isArray(value.usage.calls) || value.usage.kind === "group_summary") ? value.usage : null});
}
// A provider error on a live stream can precede the durable commit. Only
// an opted-in lookup of the exact saved request may offer a local decision.
const reviewedFailure = Symbol();
const failedStatus = new Map([
  ['provider_request_failed',502], ['provider_unavailable',503], ['provider_timeout',504],
  ['provider_network_error',502], ['provider_response_too_large',502],
  ['provider_invalid_response',502], ['provider_stream_incomplete',502],
]);
function checkedFailure(response, detail, {protocol,chat}) {
  const marker=detail?.group_terminal, usage=detail?.usage;
  const kind=chat.trigger==='proactive'?'group_proactive':chat.gathering_id?'gathering':'group_chat';
  const counters=['input_tokens','output_tokens','total_tokens'];
  const validCounts=row=>counters.every(key=>row[key]==null || Number.isSafeInteger(row[key]) && row[key]>=0);
  if(!marker || response.redirected || failedStatus.get(detail.code)!==response.status ||
      detail.request_id!==chat.request_id || detail.stage!=='provider' || detail.retryable!==false ||
      detail.in_progress || detail.disposition || detail.utterances?.length || detail.stopped || detail._group_blocks?.length ||
      marker.protocol!==protocol || marker.group_id!==chat.group_id || marker.communication_channel!==chat.communication_channel ||
      marker.gathering_id!==(chat.gathering_id??null) || usage?.kind!==kind || !Number.isSafeInteger(usage.provider_calls) ||
      usage.provider!==chat.provider || usage.model!==chat.model || !validCounts(usage) ||
      usage.provider_calls<1 || usage.provider_calls>24 || !['confirmed','unknown'].includes(usage.accounting_status))return false;
  if(protocol!==CHAT_V2)return usage.provider_calls<=2 && !Object.hasOwn(usage,'calls');
  return Array.isArray(usage.calls) && usage.calls.length===usage.provider_calls &&
    usage.calls.every((call,i)=>call?.call_index===i && ['director','speaker','repair'].includes(call.purpose) &&
      (call.character_id===null || (chat.participants||chat.members).includes(call.character_id)) &&
      ['confirmed','unknown'].includes(call.accounting_status) && validCounts(call)) &&
    counters.every(key=>(usage[key]??null)===(usage.calls.every(call=>call[key]!=null)
      ? usage.calls.reduce((sum,call)=>sum+call[key],0) : null)) &&
    usage.calls.some(call=>call.accounting_status==='unknown')===(usage.accounting_status==='unknown');
}
// A read may settle a pending call, never remove an observed call, change
// its owner or undo a previously confirmed count.
function preservesCharges(previous,next) {
  if(!previous?.provider_calls)return true;
  if(previous.provider_calls>next.provider_calls)return false;
  const consistent=(old,row)=>old && row && (old.accounting_status!=='confirmed' ||
    row.accounting_status==='confirmed' && ['input_tokens','output_tokens','total_tokens',
      'prompt_cache_hit_tokens','prompt_cache_miss_tokens'].every(key=>old[key]==null || old[key]===row[key]));
  if(!previous.calls)return consistent(previous,next);
  return Array.isArray(previous.calls) && previous.calls.every((old,i)=>{
    const row=next.calls?.[i];
    return consistent(old,row) && row.purpose===old.purpose && row.character_id===old.character_id &&
      row.image_input===old.image_input;
  });
}
export async function groupRequest(snapshot,{credential='',recovery=false,review=false,picture=null,clockHeaders={}, fetcher=fetch,signal,onEvent=()=>{},timeoutMs=120000}={}) {
  const controller=new AbortController(),abort=()=>controller.abort();signal?.addEventListener('abort',abort,{once:true});
  if(signal?.aborted)controller.abort();let timer;
  const restartTimer=()=>{clearTimeout(timer);timer=setTimeout(abort,timeoutMs);};restartTimer();
  try {
    const body=wire(snapshot,credential,recovery);if(bytes(body)>requestByteLimit(snapshot.envelope.protocol))throw Error('request_too_large');
    const requestId=(body.chat||body.summary).request_id;
    const json=JSON.stringify(body);
    const image=!recovery && picture ? picture.packet('group',json) : null;
    const checking=review && recovery && Boolean(body.chat);
    const response=await fetcher(image?.endpoint || snapshot.endpoint,{method:'POST',credentials:'same-origin',signal:controller.signal,
      ...((image||checking) && {redirect:'error'}), ...(checking && {cache:'no-store'}),
      headers:{'Content-Type':'application/json',...(recovery?{'X-Snow-Recovery-Only':'1'}:clockHeaders),
        ...(checking && {'X-Snow-Group-Terminal':'1'}),...image?.headers},body:image?.body || json});
    if(!response.ok){
      let payload;try{payload=await response.json();}catch{}
      if(image)picture.rejected?.(payload?.detail);
      const error=safeError(payload?.detail,'request_failed',requestId);
      if (!recovery && body.chat?.worn_looks && response.status === 422 && error.message === 'invalid_look' &&
          !error.usage && !error.receipt) error.rejectedLook = true;
      if(body.chat && error.message==='request_result_unavailable' && response.status!==410)throw Error('invalid_response');
      if(payload?.detail?.group_terminal){
        if(!checking || !checkedFailure(response,payload.detail,body))throw Error('invalid_response');
        error[reviewedFailure]=true;
        error.usage=payload.detail.usage;
      }
      throw error;
    }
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
        if(!recovery)restartTimer();
        total+=value.length;if(total>(snapshot.envelope.protocol==='public-group-chat-v2'?2*1024*1024:131072))throw Error('invalid_response');
        buffer+=decoder.decode(value,{stream:true}).replace(/\r/g,'');let at;
        while((at=buffer.indexOf('\n\n'))>=0){
          const part=buffer.slice(0,at);buffer=buffer.slice(at+2);
          const lines=part.split('\n'),event=lines.find(l=>l.startsWith('event:'))?.slice(6).trim();
          if(!event)continue;
          let data;try{data=JSON.parse(lines.filter(l=>l.startsWith('data:')).map(l=>l.slice(5).trimStart()).join('\n'));}catch{throw Error('invalid_response');}
          if(event==='error')throw safeError(data,'invalid_response',requestId);
          await onEvent(event,data);
          // The validated durable terminal is the result. Waiting for socket EOF
          // can turn an already committed response into a timeout/recovery state.
          if(event==='state')return data;
        }
      }
    }finally{void reader.cancel().catch(()=>{});reader.releaseLock();}
    throw Error('request_in_progress');
  }catch(error){
    if(controller.signal.aborted)throw Error('request_timeout');
    if(error instanceof TypeError)throw Error('network_error');throw error;
  }finally{clearTimeout(timer);signal?.removeEventListener('abort',abort);}
}

export class GroupClient {
  constructor(host,{store=null,fetcher=fetch,requestTimeoutMs=120000}={}) {
    this.host=host;this.fetcher=fetcher;this.requestTimeoutMs=requestTimeoutMs;this.listeners=new Set();this.active=null;this.waiting=[];this.summaryTimer=null;
    this.summaryIntents=new Set();this.summaryGeneration=0;this.closed=false;this.stopRequests=new Set();
    this.store=store||new GroupStore({database:host.storageName?.('project-snow-public-groups'),indexedDB:host.persistent?.()===false?null:globalThis.indexedDB,isWriter:host.isWriter,onMemory:()=>host.notice('浏览器不让保存群记录，关掉页面就没有了。')});
    this.ready=this.initialize();
  }
  async initialize(){
    try {
      await this.store.ready;
      if(this.host.requirePersistent&&this.store.memory)throw Error('history_storage_required');
      if(this.host.isWriter())await this.writerChanged(true);
      else await this.refresh();
    }catch(error){this.close();throw error;}
  }
  get unresolved(){return this.waiting.length>0;}
  retainedFailure(record){return record?.phase==='expired' && failedStatus.has(record.errorCode);}
  pendingChat(groupId,gatheringId=null){return pendingChat(this.waiting,groupId,gatheringId);}
  pendingSummary(groupId){return this.waiting.find(r=>r.groupId===groupId && r.operation==='summary') ?? null;}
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
    this.waiting=state.records.filter(pending);
    this.emit('change',state,{fromCloud});
    return state;
  }
  async writerChanged(owned){
    this.cancelSummary();this.active?.controller.abort();this.lastState=null;
    if(owned){await this.store.claimWriter();await this.store.finishClearAll(this.host.clearSingle);await this.deliverMemories();await this.refresh();}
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
    if(!this.host.isWriter()||this.active||input.trigger==='proactive'&&this.unresolved)throw Error('subject_generation_busy');
    round.done=this.host.withNetwork(async()=>{
      const state=await this.store.state(groupId),group=state.groups.find(g=>g.groupId===groupId);if(!group)throw Error('group_missing');
      if(pendingChat(state.records,groupId,input.gathering?.id))throw Error('subject_generation_busy');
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
      let context=this.host.context(group);if(!context.credential)throw Error('credential_invalid');
      const guardMeeting = () => {
        if(input.picture && (!input.picture.valid() || input.trigger!=="user"))throw Error("record_session_changed");
        if(followUp&&(!followUp.current()||this.closed||this.store.fence!==followUp.record.writerFence||
           this.host.approvedRoster?.(group,input.gathering?.participants)===false))throw Error('record_session_changed');
        if (context.natural && (group.createdFromGathering || input.revision!=null && input.gathering) &&
            (!input.gathering || !this.host.liveGathering?.(groupId,input.gathering.id,input.gathering.participants))) throw Error('gathering_closed');
      };
      guardMeeting();
      if(input.gathering && this.host.ensureGatheringWorld){
        // Only new gatherings need a live, signed scene. Receipt reads always
        // use the original envelope, including its original world package.
        await this.host.ensureGatheringWorld(group);
        context=this.host.context(group);
        if(!context.credential)throw Error('credential_invalid');
        guardMeeting();
      }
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
      const snapshot=await freezeDaySnapshot(chatSnapshot(localGroup,history,context,input,this.host.wornLook));
      guardMeeting();
      if(context.site_day && this.host.day && this.host.day()!==context.site_day)throw Error('group_day_changed');
      if(input.reserveRound) await input.reserveRound(snapshot.envelope.chat.request_id);
      if(input.picture && !context.v2) throw Error("image_input_unsupported");
      const record=await this.store.begin(snapshot, { imageAttached:!!input.picture, voiceMembers: input.voiceMembers, revision:input.revision, ownsDraft:input.ownsDraft,
        token:{...state.meta,groupEpoch:group.epoch} });
      try { guardMeeting(); }
      catch (error) {
        // The user left while IndexedDB was writing. No generation was submitted.
        const errorCode=error.message==='record_session_changed'?'record_session_changed':'gathering_closed';
        await this.store.commit(record,[],{phase:'failed',errorCode});
        await this.refresh();
        return null;
      }
      const result=await this.execute(record,false,context.credential,input.gathering?round:null,input.picture);
      if(result&&result.disposition!=='stopped'&&input.trigger!=='proactive'&&!(context.natural&&group.createdFromGathering))this.scheduleSummary(groupId);return result;
    });
    return await round.done;
    } finally {
      if(this.finishingMeeting===round)this.finishingMeeting=null;
      this.armSummary();
    }
  }
  async recover(requestId, {confirmFailure,current}={}) {
    await this.ready;
    if(this.reviewing===requestId)return null;
    if(this.closed||!this.host.isWriter()||this.active)throw Error('subject_generation_busy');
    const review=typeof confirmFailure==='function' && typeof current==='function' &&
      typeof this.store.retainFailure==='function' ? {} : null;
    if(review){
      if(this.reviewing || !current())return null;
      this.reviewing=requestId;
    }
    try {
      const result=await this.host.withNetwork(async()=>{
        const record=await this.store.adopt(requestId);
        if(!pending(record))return null;
        const value=await this.execute(record,true,'',null,null,review);
        if(value&&value.disposition!=='stopped'&&record.operation==='chat')this.scheduleSummary(record.groupId);
        return value;
      });
      // Do not hold the shared transport during the prompt. The authorization
      // dies with this lookup and never enters an export, sync or reload.
      const token=review?.record;
      const valid=()=>!this.closed && this.host.isWriter() && this.store.fence===token.writerFence &&
        !this.active && !this.stopRequests.has(requestId) && current();
      if(token && valid() && !this.lastState?.messages.some(m=>m.requestId===requestId && m.role==='character') &&
          await confirmFailure()===true && valid()){
        if(await this.store.retainFailure(token,valid))await this.refresh();
      }
      return result;
    }finally{if(review)this.reviewing=null;}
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
  async execute(record,recovery,credential,meeting=null,picture=null,review=null) {
    const controller=new AbortController();this.active={record,controller,recovery};this.emit('pending',{record,recovery});
    try{
      const state=await this.refresh(record);
      const saved=state.records.find(r=>r.requestId===record.requestId);
      if(!saved||!pending(saved)||state.meta.writerFence!==record.writerFence||state.meta.historyEpoch!==record.historyEpoch)return null;
      let result, lookups=0;
      do {
        if(this.closed||!this.host.isWriter()||this.store.fence!==record.writerFence||controller.signal.aborted)throw Error('request_in_progress');
        if(recovery)lookups++;
        const assembler=record.operation==='chat'?new GroupAssembler(record):null;
        if(!recovery && record.imageAttached && !picture)throw Error("image_pick_required");
        result=await groupRequest(record.snapshot,{credential,recovery,review:Boolean(review),picture,fetcher:this.fetcher,signal:controller.signal,
          timeoutMs:recovery?Math.min(this.requestTimeoutMs,15000):this.requestTimeoutMs,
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
          // Yield the shared transport even if the lease is still processing.
          // A later explicit lookup resumes from the same saved request.
          if(lookups>=3)throw Error('request_in_progress');
          await new Promise(resolve=>setTimeout(resolve,1000*2**lookups));
        }
      }while(result.in_progress===true);
      if(record.operation==='summary')await this.store.commit(record,[],{terminal:result});
      else if(result.member_memories)await this.deliverMemories(record.requestId,record.groupId);
      this.emit('complete',{record,result,recovery});return result;
    }catch(error){
      const code=/^[a-z][a-z0-9_]{0,79}$/.test(error.message)?error.message:'network_error';
      // A rejected lookup (for instance a rate limit) says nothing about the
      // earlier paid POST. Only an actual terminal receipt can release it.
      const phase=error.rejectedLook ? 'failed' : errorPhase(code);
      // A missing or malformed lookup cannot erase a previous provider
      // receipt or a published prefix, even if the server cache has expired.
      const prior=this.lastState?.records.find(row=>row.requestId===record.requestId) || record;
      const reviewed=review && recovery && error[reviewedFailure] && !prior.stopped &&
        !prior.committedSequences.length && preservesCharges(prior.usage,error.usage);
      const chatLookup=recovery && record.operation==='chat';
      const priorFailure=chatLookup && (failedStatus.has(prior.errorCode) || prior.committedSequences?.length>0);
      const protectedRound=priorFailure || chatLookup && prior.usage?.provider_calls>0;
      const lookupRejected=(recovery && phase==='failed' && (!error.receipt || priorFailure)) ||
        (protectedRound && phase==='expired');
      const preserve=protectedRound && !reviewed && (lookupRejected || phase==='recovering');
      try{
        const saved=await this.store.commit(record,[],{phase:lookupRejected?'recovering':phase,
          errorCode:preserve && prior.errorCode?prior.errorCode:code,usage:lookupRejected || preserve?null:error.usage});
        if(reviewed && saved.applied && saved.record.phase==='recovering' &&
            !saved.record.stopped && !saved.record.committedSequences.length)review.record=saved.record;
      }catch{} // stale fence cannot write even an error
      this.emit('failure',{record,code,retryAfterSeconds:error.retryAfterSeconds||0});return null;
    }finally{
      // The persisted row can still say 'pending' if the failure write was
      // interrupted. It owns its receipt, never a permanent network lock.
      this.store.releaseTransport(record);
      if(this.active?.controller===controller)this.active=null;
      if(!this.closed)await this.refresh(record);
    }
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
      const record=await this.store.begin(snapshot,{token:{...state.meta,groupEpoch:group.epoch}});
      try{
        await this.refresh();
        if(!current()){
          // The request was persisted but never sent. Do not retry the target.
          await this.store.commit(record,[],{phase:'failed',errorCode:'subject_generation_busy'});
          await this.refresh();return null;
        }
        return await this.execute(record,false,context.credential);
      }finally{this.store.releaseTransport(record);}
    });
  }
  async beginClearAll(){this.cancelSummary();this.active?.controller.abort();await this.store.beginClearAll();await this.refresh();}
  async finishClearAll(){await this.store.finishClearAll(this.host.clearSingle);await this.refresh();}
  close(){this.closed=true;this.lastState=null;this.cancelSummary();this.active?.controller.abort();this.store.close();this.listeners.clear();}
}
