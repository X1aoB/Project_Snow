// Frozen public-group protocols. Credentials exist only in a transient wire copy.
export const CHAT = 'public-group-chat-v1', SUMMARY = 'public-group-summary-v1';
export const CHAT_V2 = 'public-group-chat-v2', SUMMARY_V2 = 'public-group-summary-v2';
export const requestByteLimit = protocol => protocol===CHAT_V2||protocol===SUMMARY_V2 ? 2*1024*1024 : 65536;
const natural = chat => chat.turn_style==='natural' && chat.trigger!=='proactive';
export const speakerLimit = chat => natural(chat)||chat.communication_channel==='in_person'||chat.trigger==='proactive' ? 3 : Math.min(22,chat.members.length);
export const sameBlock=(a,b)=>Boolean(a&&b&&a.type===b.type&&a.text===b.text&&a.asset_id===b.asset_id&&a.caption===b.caption);
export const samePerformance=(a,b)=>a?.expression_state===b?.expression_state&&a?.stage_motion===b?.stage_motion;
const stickerId = value => typeof value === 'string' && /^[a-zA-Z0-9][a-zA-Z0-9_-]{5,63}$/.test(value);
function validBlock(block, types) {
  if (!block || !types.includes(block.type)) return false;
  if (block.type === 'sticker') return stickerId(block.asset_id)
    && (block.caption === undefined || typeof block.caption === 'string' && codepoints(block.caption) <= 120);
  return typeof block.text === 'string' && Boolean(block.text.trim());
}
export const CHAT_PATH = '/public/v2/group/chat/stream', SUMMARY_PATH = '/public/v2/group/chat/summarize';
export const clone = value => structuredClone(value);
export const codepoints = value => [...String(value)].length;
export const bytes = value => new TextEncoder().encode(typeof value === 'string' ? value : JSON.stringify(value)).length;
export const uuid = () => crypto.randomUUID();
export const stamp = () => new Date().toISOString();
export const pending = record => ['pending','recovering'].includes(record.phase);

export function capability(value) {
  return value?.protocol === CHAT && value?.summary_protocol === SUMMARY
    ? {text: value.enabled === true, gathering: value.gathering_enabled === true} : {text:false,gathering:false};
}
export function membersValid(members, former = [], registry = null) {
  const all=[...members,...former];
  return members.length>=2 && new Set(all).size===all.length && all.every(id=>/^[0-9a-f]{12}$/.test(id)&&(!registry||registry.includes(id)));
}
export function newGroup(members, names, title='') {
  if(!membersValid(members))throw Error('invalid_group_members');
  const now=stamp();
  return {groupId:uuid(),title:([...title.trim()].slice(0,80).join('')||members.slice(0,3).map(id=>names(id)).join('、')).slice(0,80),
    members:[...members],formerMembers:[],epoch:uuid(),membershipRevision:0,createdAt:now,updatedAt:now,lastMessageAt:null,
    summary:'',summaryThroughSeq:0,nextSeq:1,nextRoundSeq:1};
}
export function editedMembers(group, members) {
  const former=[...new Set([...group.formerMembers,...group.members.filter(id=>!members.includes(id))])].filter(id=>!members.includes(id));
  if(!membersValid(members,former))throw Error('invalid_group_members');
  const changed=JSON.stringify(members)!==JSON.stringify(group.members)||JSON.stringify(former)!==JSON.stringify(group.formerMembers);
  const drafts=clone(group.drafts);
  if(changed && drafts)for(const draft of Object.values(drafts))if(draft?.quote){ draft.quote=null; draft.quoteMention=""; }
  return {...clone(group),members:[...members],formerMembers:former,membershipRevision:group.membershipRevision+Number(changed),
    ...(changed ? {summary:"", summaryThroughSeq:0, ...(drafts ? {drafts} : {})} : {}),updatedAt:stamp()};
}
export function completeRounds(messages, records) {
  const rows=[], byRequest=new Map();
  for(const message of messages) {
    let lines=byRequest.get(message.requestId);
    if(!lines)byRequest.set(message.requestId,lines=[]);
    lines.push(message);
  }
  for(const record of records.filter(r=>r.operation==='chat')) {
    const lines=byRequest.get(record.requestId)||[];
    const utterances=lines.filter(m=>m.role==='character').sort((a,b)=>a.utteranceIndex-b.utteranceIndex);
    const user=lines.find(m=>m.role==='user');
    const stopped=record.stopped===true||record.importedPhase==='stopped';
    if(!user||!utterances.length&&!stopped)continue;
    rows.push({round_id:record.requestId,round_seq:user.roundSeq,communication_channel:user.channel,
      ...(user.trigger && user.trigger !== 'user' ? {trigger:user.trigger} : {}),
      status:stopped?'stopped':record.phase==='committed'&&utterances.every(m=>m.status==='final')?'complete':'partial',
      user:{content_blocks:clone(user.contentBlocks),created_at:user.createdAt},
      utterances:utterances.map(m=>({speaker:m.characterId,content_blocks:clone(m.contentBlocks),created_at:m.createdAt}))});
  }
  return rows.sort((a,b)=>a.round_seq-b.round_seq);
}
export async function freezeDaySnapshot(snapshot) {
  const inner = snapshot.envelope.chat || snapshot.envelope.summary;
  if (!inner.expected_site_day) return snapshot;
  const fields = {continuity_nonce:inner.request_id};
  for (const key of ["expected_site_day", "continuity_decision", "previous_segment_id"]) {
    if (inner[key]) fields[key] = inner[key];
    delete inner[key];
  }
  const parts = [fields.continuity_nonce, fields.expected_site_day, fields.continuity_decision, fields.previous_segment_id];
  const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(parts.join("\n")));
  const bytes = new Uint8Array(hash, 0, 16);
  bytes[6] = (bytes[6] & 15) | 128; bytes[8] = (bytes[8] & 63) | 128;
  const hex = Array.from(bytes, b => b.toString(16).padStart(2, "0")).join("");
  inner.request_id = [hex.slice(0,8),hex.slice(8,12),hex.slice(12,16),hex.slice(16,20),hex.slice(20)].join("-");
  // The persisted envelope alone must remain readable by the prior client and server.
  snapshot.dayContext = fields;
  return snapshot;
}
export function wire(snapshot, credential, recovery=false, includeDayContext=!recovery) {
  assertSnapshot(snapshot);
  const envelope=clone(snapshot.envelope),inner=envelope.chat||envelope.summary;
  if (includeDayContext && snapshot.dayContext) Object.assign(inner,snapshot.dayContext);
  if(!recovery)inner.credential=credential;
  return envelope;
}
export function assertSnapshot(snapshot) {
  const operation=snapshot?.endpoint===CHAT_PATH?'chat':snapshot?.endpoint===SUMMARY_PATH?'summary':null;
  const e=snapshot?.envelope,d=e?.[operation];
  if(!operation||!(operation==='chat'?[CHAT,CHAT_V2]:[SUMMARY,SUMMARY_V2]).includes(e.protocol)||!d||Object.hasOwn(d,'credential'))throw Error('invalid_group_snapshot');
  if(typeof d.request_id!=='string'||typeof d.group_id!=='string')throw Error('invalid_group_snapshot');
  return operation;
}
function boundedSnapshot(snapshot, credential, summaryBatch=false) {
  const d=snapshot.envelope.chat||snapshot.envelope.summary;
  // The day nonce is appended only when the writer freezes a new v2 request.
  const nonceBytes=d.expected_site_day ? bytes(',"continuity_nonce":"' + d.request_id + '"') : 0;
  const limit=requestByteLimit(snapshot.envelope.protocol)-nonceBytes;
  if(d.state_package&&bytes(d.state_package)>32768)throw Error('request_too_large');
  while(bytes(wire(snapshot,credential))>limit && d.recent_history.length>(summaryBatch?1:0)) {
    if(summaryBatch)d.recent_history.pop();else d.recent_history.shift();
  }
  if(!summaryBatch)while(bytes(wire(snapshot,credential))>limit&&d.history_summary) {
    const parts=d.history_summary.split(/\n\s*\n/);parts.pop();d.history_summary=parts.join('\n\n');
  }
  let excess=bytes(wire(snapshot,credential))-limit;
  if(excess>0&&snapshot.envelope.protocol===CHAT_V2&&d.memories){
    // Lists are ranked by relevance. Remove the least relevant receipt from
    // the fullest owner first, keeping the remaining owners represented.
    while(excess>0){
      const owner=Object.keys(d.memories).sort((a,b)=>d.memories[b].length-d.memories[a].length)[0];
      if(!owner)break;
      const list=d.memories[owner], removed=list.pop();
      if(removed)excess-=bytes(removed)+(list.length?1:0);
      if(!list.length){delete d.memories[owner];excess-=bytes(JSON.stringify(owner))+3;}
    }
  }
  if(excess>0||bytes(wire(snapshot,credential))>limit)throw Error('request_too_large');
  if(summaryBatch)d.target_through_seq=d.recent_history.at(-1).round_seq;
  return snapshot;
}
// Build new v1 requests from a mixed local history after individual v2 flags are
// turned off. Persisted snapshots and original messages are never rewritten.
function compatibleHistory(rounds, v2) {
  if(v2)return rounds;
  const project=block=>block.type==='sticker'?{type:'message',text:'［贴纸］'+(block.caption||'')}:block;
  return rounds.filter(turn=>turn.status!=='stopped'&&turn.utterances.length<=3).map(turn=>{
    if(!turn.trigger && ![...(turn.user?.content_blocks||[]),...(turn.utterances||[]).flatMap(u=>u.content_blocks)].some(b=>b.type==='sticker'))return turn;
    const {trigger,...row}=turn;
    const user=row.user.content_blocks.map(project);
    if(!user.length)user.push({type:row.communication_channel==='in_person'?'action':'message',text:'（此轮由角色接续，分析员没有发言。）'});
    return {...row,user:{...row.user,content_blocks:user},utterances:row.utterances.map(u=>({...u,content_blocks:u.content_blocks.map(project)}))};
  });
}
const siteDate = new Intl.DateTimeFormat("en-CA", {timeZone:"Asia/Hong_Kong",year:"numeric",month:"2-digit",day:"2-digit"});
export function siteDay(instant = Date.now()) {
  const parts = Object.fromEntries(siteDate.formatToParts(new Date(instant)).map(p => [p.type,p.value]));
  return [parts.year,parts.month,parts.day].join("-");
}

function groupContinuity(group, rounds, context) {
  if (!context.v2 || !context.site_day) return {rounds, fields:{}};
  const changed = group.siteDay !== context.site_day;
  const decision = changed ? context.continuity_decision : "";
  const fresh = decision === "start_today";
  const floor = fresh ? context.site_day : group.segmentStartDay;
  return {
    rounds: floor ? rounds.filter(r => siteDay(r.user.created_at) >= floor) : rounds,
    fields: {
      expected_site_day:context.site_day,
      ...(decision ? {continuity_decision:decision} : {}),
      ...(!fresh && group.segmentId ? {previous_segment_id:group.segmentId} : {}),
      ...(fresh ? {history_summary:""} : {})
    }
  };
}
function common(group, context, requestId) {
  return {request_id:requestId,group_id:group.groupId,provider:context.provider,model:context.model,
    ...(context.reasoning_effort!=null?{reasoning_effort:context.reasoning_effort}:{}),members:[...group.members],former_members:[...group.formerMembers],
    history_summary:group.summary,summary_through_seq:group.summaryThroughSeq};
}
export function chatSnapshot(group, rounds, context, input, wornLook) {
  const {blocks, gathering=null, requestId=uuid(), quote=null, trigger='user'} = input;
  const v2=context.v2===true;
  const channel=gathering?'in_person':'text', allowed=gathering?['speech','action']:v2?['message','sticker']:['message'];
  const scope=gathering?.participants||group.members;
  const mentions=input.mentions || (input.mention ? [input.mention] : []);
  const explicitLimit=v2?Math.min(22,scope.length):1;
  if(!Array.isArray(mentions)||mentions.length>explicitLimit||new Set(mentions).size!==mentions.length
      ||mentions.some(id=>!scope.includes(id)))throw Error('invalid_group_mention');
  if(quote && (!v2 || !quote.text?.trim() || codepoints(quote.text)>200 || (quote.character_id && !scope.includes(quote.character_id))))
    throw Error('invalid_group_mention');
  const priority=[...new Set([...mentions,quote?.character_id].filter(Boolean))];
  if(priority.length>explicitLimit)throw Error('invalid_group_mention');
  if(!Array.isArray(blocks)||(!blocks.length&&!(v2&&['continue','proactive'].includes(trigger)))||blocks.length>8
    ||blocks.some((b,index)=>!validBlock(b,allowed)||(b.type==='sticker'&&index!==blocks.length-1))
    ||blocks.reduce((n,b)=>n+codepoints(b.text||b.caption||''),0)>2000)throw Error('invalid_request');
  if(gathering&&(!membersValid(scope)||scope.some(id=>!group.members.includes(id))))throw Error('invalid_group_participants');
  const continuity=groupContinuity(group,rounds,context);
  const chat={...common(group,context,requestId),...continuity.fields,round_seq:group.nextRoundSeq,communication_channel:channel,mention:priority[0]||'',
    content_blocks:clone(blocks),recent_history:clone(compatibleHistory(continuity.rounds.slice(-12),v2)),state_package:context.state_package||'',local_day_key:context.local_day_key,
    ...(gathering?{gathering_id:gathering.id,participants:[...scope]}:{})};
  if(v2) {
    Object.assign(chat,{mentions:[...mentions],trigger});
    if (wornLook) {
      const entries = [];
      for (const id of scope) {
        const look = wornLook(id)?.look_id;
        if (typeof look === 'string' && /^look-[a-z0-9-]{1,36}$/.test(look)) entries.push([id, look]);
      }
      if (entries.length) chat.worn_looks = Object.fromEntries(entries);
    }
    if (context.natural && trigger!=="proactive") chat.turn_style="natural";
    if(quote)chat.quote=clone(quote);
    if(input.topic)chat.topic=input.topic;
    if(!gathering && context.groupName)chat.group_name=[...context.groupName].slice(0,80).join("");
    if(context.speakerLinks)chat.speaker_links=clone(context.speakerLinks);
    if(gathering?.location)chat.location=gathering.location;
    if(context.memories && Object.keys(context.memories).length)chat.memories=clone(context.memories);
  }
  return boundedSnapshot({endpoint:CHAT_PATH,envelope:{protocol:v2?CHAT_V2:CHAT,chat}},context.credential);
}
export const MIN_SUMMARY_ROUNDS = 11;
export function summarySnapshot(group, rounds, records, context, {retry=false}={}) {
  const continuity=groupContinuity(group,rounds,context);
  const remaining=continuity.rounds.filter(r=>r.round_seq>group.summaryThroughSeq);
  if(remaining.filter(r=>r.status==='complete').length<MIN_SUMMARY_ROUNDS||records.some(r=>r.operation==='summary'&&pending(r)))return null;
  const batch=remaining.slice(0,-2).slice(0,12);if(!batch.length||!context.v2&&batch.some(turn=>turn.utterances.length>3||turn.status==='stopped'))return null;
  const snapshot=boundedSnapshot({endpoint:SUMMARY_PATH,envelope:{protocol:context.v2?SUMMARY_V2:SUMMARY,summary:{...common(group,context,uuid()),...continuity.fields,
    recent_history:clone(compatibleHistory(batch,context.v2)),target_through_seq:batch.at(-1).round_seq}}},context.credential,true);
  const target=snapshot.envelope.summary.target_through_seq;
  if(!retry&&records.some(r=>r.operation==='summary'&&r.phase==='failed'&&r.snapshot.envelope.summary.target_through_seq>=target))return null;
  return snapshot;
}
export function errorPhase(code) {
  if(code==='request_result_unavailable')return 'expired';
  // Only confirmed rejections/validation failures permit a new user-requested
  // round. An unfamiliar server code (including an upstream 5xx) cannot prove
  // that an attempted provider request finished or incurred no cost.
  if(['group_day_changed','proactive_messages_disabled','proactive_quiet','record_session_changed','group_chat_disabled','group_gathering_disabled','group_summary_disabled',
    'invalid_request','request_too_large','request_read_timeout','host_rejected','origin_rejected','json_required',
    'invalid_group_members','invalid_group_participants',
    'group_feature_disabled','sticker_unavailable','invalid_group_mention','invalid_group_history','invalid_group_summary','invalid_group_snapshot',
    'group_call_limit','group_mention_unavailable','group_members_unavailable','content_safety',
    'generation_validation','summary_validation','request_id_conflict',
    'credential_invalid','credential_revoked','provider_not_enabled','reasoning_effort_not_supported',
    'subject_generation_busy','generation_queue_full','rate_limit_exceeded','service_draining',
    'provider_quota_exhausted','provider_model_unavailable','provider_parameter_rejected','provider_region_unavailable',
    'provider_credential_rejected','provider_rate_limited','provider_redirect_rejected','provider_endpoint_unavailable',
    'subscription_disabled','subscription_not_connected','subscription_model_unavailable',
    'subscription_effort_unavailable','subscription_busy','subscription_protocol_error','subscription_request_too_large'].includes(code))return 'failed';
  return 'recovering';
}

export class GroupAssembler {
  constructor(record) {this.record=record;this.blocks=new Map();this.utterances=new Map();this.completed=new Set();this.terminal=null;}
  accept(event,value) {
    const d=this.record.snapshot.envelope.chat;
    if(!d||value.request_id!==d.request_id||value.group_id!==d.group_id)throw Error('invalid_response');
    const perSpeaker=this.record.snapshot.envelope.protocol===CHAT_V2&&(value.delivery_version===2||Object.hasOwn(value,'block_count'));
    const limit=perSpeaker?speakerLimit(d):3;
    if(event==='progress'||event==='error')return [];
    if(event==='state') {
      const stopped=perSpeaker&&value.disposition==='stopped';
      const emptyAllowed=stopped||perSpeaker&&value.in_progress===true&&value.disposition==='partial';
      if(value.protocol!==this.record.snapshot.envelope.protocol||value.communication_channel!==d.communication_channel||!stopped&&!['complete','partial'].includes(value.disposition)||!Array.isArray(value.utterances)||!emptyAllowed&&!value.utterances.length||value.utterances.length>limit)throw Error('invalid_response');
      if((value.in_progress===true&&(!perSpeaker||value.disposition==='complete'))
        ||[...this.blocks.values()].some(block=>Object.hasOwn(block,'block_count')!==perSpeaker))throw Error('invalid_response');
      const counts=new Map();
      for(const [index,u] of value.utterances.entries()){
        this.checkUtterance(u,d);counts.set(u.character_id,(counts.get(u.character_id)||0)+1);
        if(u.utterance_index!==index||counts.get(u.character_id)>(perSpeaker&&!natural(d)?1:2)||perSpeaker&&natural(d)&&index>0&&value.utterances[index-1].character_id===u.character_id)throw Error('invalid_response');
        const prior=this.utterances.get(index);
        if(prior&&(prior.character_id!==u.character_id||!samePerformance(prior.performance,u.performance)
          ||prior.content_blocks.some((b,i)=>!sameBlock(b,u.content_blocks[i]))
          ||(this.completed.has(index)&&prior.content_blocks.length!==u.content_blocks.length)))throw Error('invalid_response');
      }
      const explicit=perSpeaker?[...(d.mentions||[]),d.mention!==d.quote?.character_id?d.mention:null,d.quote?.character_id]:[d.quote?.character_id,d.mention,...(d.mentions||[])];
      const priority=[...new Set(explicit.filter(Boolean))];
      const absent=new Set((value.unavailable_members||[]).map(row=>row.character_id));
      const available=perSpeaker?priority.filter(id=>!absent.has(id)).slice(0,limit):priority;
      const expected=natural(d)?available.slice(0,value.utterances.length ? 1:0):perSpeaker&&value.disposition!=='complete'?available.filter(id=>counts.has(id)):available;
      if(expected.some((id,index)=>value.utterances[index]?.character_id!==id)
        ||value.utterances.flatMap(u=>u.content_blocks).filter(b=>b.type==='sticker').length>1)throw Error('invalid_response');
      if([...this.utterances.keys()].some(i=>i>=value.utterances.length))throw Error('invalid_response');
      // Memory is auxiliary to a confirmed chat. Copy only receipts bound to this
      // request, audience and owner. The server verifies their proof on reuse.
      if(Object.hasOwn(value,'member_memories')){
        const incoming=value.member_memories,accepted={};
        for(const id of d.participants||d.members){
          const rows=incoming?.[id];
          const maxReceipts=perSpeaker?Math.min(22,(d.participants||d.members).length)+2:3;
          if(value.protocol!==CHAT_V2||!Array.isArray(rows)||rows.length>maxReceipts)continue;
          const valid=rows.filter((row,index)=>{
            if(!row)return false;
            const {memory:m,proof}=row, prefix='g:'+d.request_id+':'+id+':';
            const validId=perSpeaker?m?.memory_id===prefix+index:[0,1,2].some(i=>m?.memory_id===prefix+i);
            return m?.source_request_id===d.request_id&&m.segment_id===d.group_id&&validId
            &&typeof m.value==='string'&&m.value.length>0&&codepoints(m.value)<=160
            &&['user_statement','shared_scene_event','assistant_commitment','communicator_topic'].includes(m.kind)
            &&typeof proof==='string'&&proof.length>0&&proof.length<=1536;
          });
          if(valid.length)accepted[id]=valid;
        }
        value.member_memories=accepted;
      }
      this.terminal=clone(value);
      return value.utterances.filter(u=>!this.completed.has(u.utterance_index)).map(u=>this.finish(u,value.voice_proofs?.[u.utterance_index]));
    }
    if(event!=='committed_block'||value.communication_channel!==d.communication_channel||!Number.isInteger(value.sequence)||value.sequence<0||value.sequence>=limit*2)throw Error('invalid_response');
    if(perSpeaker&&(!Number.isInteger(value.block_count)||value.block_count<1||value.block_count>2||value.block_index>=value.block_count))throw Error('invalid_response');
    const prior=this.blocks.get(value.sequence);
    if(prior){if(JSON.stringify(prior)!==JSON.stringify(value))throw Error('invalid_response');return [];}
    if(value.sequence!==this.blocks.size)throw Error('invalid_response');
    this.blocks.set(value.sequence,clone(value));
    const index=value.utterance_index;
    if(!Number.isInteger(index)||index<0||index>=limit||!Number.isInteger(value.block_index)||value.block_index<0||value.block_index>1)throw Error('invalid_response');
    const previous=this.utterances.get(index-1),ready=[];
    if(previous&&!this.completed.has(index-1)){if(perSpeaker)throw Error('invalid_response');ready.push(this.finish(previous));}
    let u=this.utterances.get(index);
    if(!u){if(value.block_index!==0||index!==this.utterances.size||(!perSpeaker&&index===0&&d.mention&&value.character_id!==d.mention)
      ||[...this.utterances.values()].filter(x=>x.character_id===value.character_id).length>=(perSpeaker&&!natural(d)?1:2)||perSpeaker&&natural(d)&&this.utterances.get(index-1)?.character_id===value.character_id)throw Error('invalid_response');u={utterance_index:index,character_id:value.character_id,content_blocks:[],used_document_ids:[],...(value.performance?{performance:clone(value.performance)}:{})};this.utterances.set(index,u);}
    else if(this.completed.has(index)||value.performance||this.blocks.get(value.sequence-1)?.block_count!==value.block_count)throw Error('invalid_response');
    if(u.character_id!==value.character_id||value.block_index!==u.content_blocks.length)throw Error('invalid_response');
    if(value.block?.type==='sticker'&&[...this.utterances.values()].some(row=>row.content_blocks.some(b=>b.type==='sticker')))throw Error('invalid_response');
    u.content_blocks.push(clone(value.block));this.checkUtterance(u,d);
    // New deliveries declare the complete utterance size. Old multi-block
    // results finish at the next utterance or the durable terminal.
    if(perSpeaker?u.content_blocks.length===value.block_count:(d.communication_channel==='text'&&this.record.snapshot.envelope.protocol===CHAT))ready.push(this.finish(u,value.voice_proof));
    return ready;
  }
  checkUtterance(u,d) {
    const scope=d.participants||d.members,types=d.communication_channel==='text'?(this.record.snapshot.envelope.protocol===CHAT_V2?['message','sticker']:['message']):['speech','action'];
    if(!scope.includes(u.character_id)||!Number.isInteger(u.utterance_index)||u.utterance_index<0||u.utterance_index>=Math.max(3,speakerLimit(d))
      ||!Array.isArray(u.content_blocks)||u.content_blocks.length<1||u.content_blocks.length>types.length
      ||u.content_blocks.some(b=>!validBlock(b,types))
      ||new Set(u.content_blocks.map(b=>b.type)).size!==u.content_blocks.length
      ||u.content_blocks.reduce((n,b)=>n+codepoints(b.text||b.caption||''),0)>(d.communication_channel==='text'?200:2000)
      ||(d.communication_channel==='in_person'&&!u.performance)||(d.communication_channel==='text'&&u.performance))throw Error('invalid_response');
    if(u.performance&&(!['neutral','gentle_smile','happy','amused','teasing','relieved','serious','focused','thinking','confused','skeptical','concerned','surprised','embarrassed','sad','disappointed','annoyed','angry'].includes(u.performance.expression_state)
      ||!['none','lean_in','tremble','recoil','startle'].includes(u.performance.stage_motion)||Object.keys(u.performance).length!==2))throw Error('invalid_response');
  }
  finish(u,proof) {this.completed.add(u.utterance_index);return {...clone(u),...(/^[0-9a-f]{40}$/.test(proof)?{voice_proof:proof}:{})};}
}
