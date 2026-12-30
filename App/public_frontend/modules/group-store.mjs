import {clone,uuid,stamp,editedMembers,assertSnapshot,pending,sameBlock,samePerformance} from './group-protocol.mjs';
import {buildGroupBackup,parseGroupBackup} from './group-backup.mjs';
export const GROUP_DB='project-snow-public-groups',GROUP_DB_VERSION=1;
const STORES=['groups','group_messages','group_records','group_meta'];
const KEYS={groups:'groupId',group_messages:'id',group_records:'requestId',group_meta:'key'};
const initialMeta=()=>({key:'global',historyEpoch:0,writerFence:0,clearPending:false});
const bubbleCount=blocks=>Array.isArray(blocks)?blocks.filter(b=>b?.type==='sticker'||b?.type==='message'&&typeof b.text==='string'&&b.text.trim()).length:0;
// Keep only out-of-order exceptions beside device-local drafts. Neither the
// cloud projection nor the backup (including older clients) copies drafts.
function carry(group,ids) {
  if(ids.length)(group.drafts||={}).unreadCarry=ids;
  else if(group.drafts)delete group.drafts.unreadCarry;
}

// A text thread and each meeting share their group history, but a lost receipt
// in one of them must not disable manual input in the others.
export function pendingChat(records,groupId,gatheringId=null) {
  return records.find(r=>r.groupId===groupId && r.operation==='chat' && pending(r) &&
    (r.snapshot?.envelope?.chat?.gathering_id ?? null)===gatheringId) ?? null;
}

// Backup and replay require contiguous rounds. A receipt for an older meeting
// can now arrive after a newer round. Move the tail backwards through the
// unique groupSeq index, preserving message IDs, drafts and read positions.
async function reserveLines(t,group,record,lines) {
  const user=await t.get('group_messages',record.requestId+':-1');
  if(!user||user.groupId!==group.groupId)throw Error('invalid_group_history');
  const at=user.seq+1+lines[0].utterance_index;
  if(at>group.nextSeq)throw Error('invalid_response');
  if(at<group.nextSeq){
    const rows=t.byGroup ? await t.byGroup('group_messages',group.groupId)
      : (await t.all('group_messages')).filter(m=>m.groupId===group.groupId);
    const later=rows.filter(m=>m.seq>=at).sort((a,b)=>b.seq-a.seq);
    for(const message of later){
      message.seq+=lines.length;
      await t.put('group_messages',message);
    }
    if(at<=group.lastReadSeq){
      group.lastReadSeq+=lines.length;
      if(user.channel==='text')carry(group,[...(group.drafts?.unreadCarry||[]),
        ...lines.map(u=>record.requestId+':'+u.utterance_index)]);
    }
  }
  group.nextSeq+=lines.length;
  return {seq:at,roundSeq:user.roundSeq};
}

export class GroupStore {
  constructor({indexedDB=globalThis.indexedDB,database=GROUP_DB,isWriter=()=>false,onMemory=()=>{}}={}) {
    this.database=database;this.factory=indexedDB;this.isWriter=isWriter;this.onMemory=onMemory;this.db=null;this.memory=null;this.fence=null;this.claimGeneration=0;this.queue=Promise.resolve();this.clearOperation=null;
    this.liveRequest=null;
    this.ready=this.open();
  }
  async open() {
    try {
      if(!this.factory)throw Error('storage_unavailable');
      this.db=await new Promise((resolve,reject)=>{
        const request=this.factory.open(this.database,GROUP_DB_VERSION);let settled=false;
        request.onupgradeneeded=()=>{
          const db=request.result,g=db.createObjectStore('groups',{keyPath:'groupId'});g.createIndex('updatedAt','updatedAt');
          const m=db.createObjectStore('group_messages',{keyPath:'id'});m.createIndex('groupSeq',['groupId','seq'],{unique:true});m.createIndex('requestId','requestId');m.createIndex('requestUtterance',['requestId','utteranceIndex'],{unique:true});
          const r=db.createObjectStore('group_records',{keyPath:'requestId'});r.createIndex('groupId','groupId');r.createIndex('phase','phase');
          db.createObjectStore('group_meta',{keyPath:'key'}).put(initialMeta());
        };
        request.onsuccess=()=>{if(settled){request.result.close();return;}settled=true;resolve(request.result);};
        request.onerror=request.onblocked=()=>{if(!settled){settled=true;reject(Error('storage_unavailable'));}};
      });
      this.db.onversionchange=()=>{this.db.close();this.fence=null;};
    }catch {this.memory=Object.fromEntries(STORES.map(n=>[n,new Map()]));this.memory.group_meta.set('global',initialMeta());this.onMemory();}
  }
  async transaction(write, action) {
    await this.ready;
    const run=async()=>{
      if(this.memory){
        const data=write?clone(this.memory):this.memory;
        const t={get:async(n,k)=>clone(data[n].get(k)),all:async n=>clone([...data[n].values()]),
          keys:async n=>[...data[n].keys()],
          put:async(n,v)=>data[n].set(v[KEYS[n]],clone(v)),delete:async(n,k)=>data[n].delete(k),clear:async n=>data[n].clear()};
        const result=await action(t);if(write)this.memory=data;return clone(result);
      }
      const tx=this.db.transaction(STORES,write?'readwrite':'readonly');
      const complete=new Promise((resolve,reject)=>{tx.oncomplete=resolve;tx.onabort=tx.onerror=()=>reject(tx.error||Error('history_storage_required'));});
      complete.catch(()=>{});
      const request=r=>new Promise((resolve,reject)=>{r.onsuccess=()=>resolve(r.result);r.onerror=()=>reject(r.error);});
      const t={get:(n,k)=>request(tx.objectStore(n).get(k)),all:n=>request(tx.objectStore(n).getAll()),
        keys:n=>request(tx.objectStore(n).getAllKeys()),
        // The v1 store already has these indexes. Older adapters can still use a scan.
        byGroup:globalThis.IDBKeyRange ? (name,id)=>request(name==='group_records'
          ? tx.objectStore(name).index('groupId').getAll(id)
          : tx.objectStore(name).index('groupSeq').getAll(IDBKeyRange.bound([id],[id,[]]))) : null,
        byRequest:id=>request(tx.objectStore('group_messages').index('requestId').getAll(id)),
        pendingRecords:async()=>{const index=tx.objectStore('group_records').index('phase');
          return (await Promise.all(['pending','recovering'].map(phase=>request(index.getAll(phase))))).flat();},
        put:(n,v)=>request(tx.objectStore(n).put(clone(v))),delete:(n,k)=>request(tx.objectStore(n).delete(k)),clear:n=>request(tx.objectStore(n).clear())};
      try{const result=await action(t);await complete;return clone(result);}catch(error){try{tx.abort();}catch{}await complete.catch(()=>{});throw error;}
    };
    const result=this.queue.then(run,run);this.queue=result.catch(()=>{});return result;
  }
  async claimWriter() {
    if(!this.isWriter())throw Error('history_busy');
    const generation=++this.claimGeneration;
    const fence=await this.transaction(true,async t=>{const meta=await t.get('group_meta','global')||initialMeta();
      if(!this.isWriter()||generation!==this.claimGeneration)throw Error('history_busy');
      meta.writerFence++;await t.put('group_meta',meta);return meta.writerFence;});
    if(!this.isWriter()||generation!==this.claimGeneration)throw Error('history_busy');this.fence=fence;
    return this.fence;
  }
  releaseWriter(){this.claimGeneration++;this.fence=null;this.liveRequest=null;}
  releaseTransport(record){
    if(this.liveRequest===record.requestId&&this.fence===record.writerFence)this.liveRequest=null;
  }
  async guard(t, token=null, {allowPending=false}={}) {
    const meta=await t.get('group_meta','global');
    if(!this.isWriter()||this.fence===null||meta.writerFence!==this.fence||(meta.clearPending&&!allowPending)
      ||(token&&(token.writerFence!==meta.writerFence||token.historyEpoch!==meta.historyEpoch)))throw Error('history_busy');
    return meta;
  }
  async usageRecords() {
    return this.transaction(false,async t=>{
      if((await t.get('group_meta','global')).clearPending)return [];
      return (await t.all('group_records')).filter(r=>r.usage).map(r=>({
        groupId:r.groupId, day:r.siteDay, createdAt:r.createdAt, usage:r.usage, proactive:r.snapshot?.envelope?.chat?.trigger==='proactive'
      }));
    });
  }
  async state(groupId=null) {
    return this.transaction(false,async t=>{
      const meta=await t.get('group_meta','global');
      if(meta.clearPending)return {meta,groups:[],messages:[],records:[]};
      const rows=async name=>groupId&&t.byGroup?t.byGroup(name,groupId):
        (await t.all(name)).filter(r=>!groupId||r.groupId===groupId);
      const [groups,messages,records]=await Promise.all([t.all('groups'),rows('group_messages'),rows('group_records')]);
      return {meta,groups:groups.sort((a,b)=>b.updatedAt.localeCompare(a.updatedAt)),
        messages:messages.sort((a,b)=>a.seq-b.seq),records};
    });
  }
  async messageIds() {
    return this.transaction(false,async t=>{
      if(this.memory)throw Error('history_storage_required');
      await this.guard(t);
      return t.keys('group_messages');
    });
  }
  async backupGuard(t,token=null) {
    const meta=await this.guard(t,token,{allowPending:true});
    if(meta.clearPending||(await t.all('group_records')).some(pending))throw Error('group_backup_pending');
    return this.guard(t,token||{writerFence:meta.writerFence,historyEpoch:meta.historyEpoch},{allowPending:true});
  }
  async exportBackup() {
    return this.transaction(false,async t=>{
      const meta=await this.backupGuard(t),token={writerFence:meta.writerFence,historyEpoch:meta.historyEpoch};
      const backup=buildGroupBackup({meta,groups:await t.all('groups'),messages:await t.all('group_messages'),records:await t.all('group_records')});
      await this.backupGuard(t,token);return backup;
    });
  }
  async create(group) {return this.transaction(true,async t=>{await this.guard(t);if(await t.get('groups',group.groupId))throw Error('group_exists');await t.put('groups',group);return group;});}
  async edit(groupId,members,title) {return this.transaction(true,async t=>{await this.guard(t);const old=await t.get('groups',groupId);if(!old)throw Error('group_missing');const g=editedMembers(old,members);g.title=[...title.trim()].slice(0,80).join('')||old.title;await t.put('groups',g);return g;});}
  async updateLocal(groupId, change) {
    return this.transaction(true, async t => {
      await this.guard(t);
      const group = await t.get('groups', groupId);
      if (!group) throw Error('group_missing');
      await change(group, t);
      await t.put('groups', group);
      return group;
    });
  }
  saveDraft(groupId, channel, draft) {
    return this.updateLocal(groupId, group => {
      group.drafts = {...group.drafts, [channel]: clone(draft)};
    });
  }
  markRead(groupId, seq, seen) {
    const visible = seen && new Set(seen);
    return this.updateLocal(groupId, group => {
      group.lastReadSeq = Math.max(group.lastReadSeq || 0, Math.min(seq, group.nextSeq - 1));
      // A sync can append an older unread ID between rendering and this transaction.
      carry(group, visible ? (group.drafts?.unreadCarry || []).filter(id => !visible.has(id)) : []);
    });
  }
  favorite(groupId, messageId) {
    return this.updateLocal(groupId, async (group,t) => {
      const message = await t.get('group_messages',messageId);
      if (!message || message.groupId !== groupId) throw Error('invalid_group_history');
      message.favorite = !message.favorite;
      await t.put('group_messages', message);
    });
  }
  clearSummary(groupId) {
    return this.updateLocal(groupId, async (group,t) => {
      if ((await t.all('group_records')).some(r => r.groupId === groupId && pending(r))) throw Error('subject_generation_busy');
      group.summary = '';
      group.summaryThroughSeq = 0;
    });
  }
  async removeRows(t,groupId) {for(const name of ['group_messages','group_records'])for(const row of await t.all(name))if(row.groupId===groupId)await t.delete(name,row[KEYS[name]]);}
  async remove(groupId) {return this.transaction(true,async t=>{await this.guard(t);await this.removeRows(t,groupId);await t.delete('groups',groupId);});}
  async clear(groupId) {return this.transaction(true,async t=>{await this.guard(t);const g=await t.get('groups',groupId);if(!g)return;await this.removeRows(t,groupId);Object.assign(g,{epoch:uuid(),summary:'',summaryThroughSeq:0,siteDay:null,segmentId:null,segmentStartDay:null,lastReadSeq:0,drafts:{},nextSeq:1,nextRoundSeq:1,lastMessageAt:null,updatedAt:stamp()});await t.put('groups',g);return g;});}
  async begin(snapshot, { voiceMembers = [], imageAttached = false, revision, ownsDraft, token=null } = {}) {
    const operation=assertSnapshot(snapshot),d=snapshot.envelope[operation];
    return this.transaction(true,async t=>{
      const meta=await this.guard(t,token),g=await t.get('groups',d.group_id);
      if(token && token.groupEpoch!==g?.epoch)throw Error('history_busy');
      if(!g||(revision!=null && revision!==g.membershipRevision)||JSON.stringify(g.members)!==JSON.stringify(d.members)||JSON.stringify(g.formerMembers)!==JSON.stringify(d.former_members))throw Error('membership_changed');
      if(await t.get('group_records',d.request_id))throw Error('request_id_conflict');
      const waiting=t.pendingRecords?await t.pendingRecords():(await t.all('group_records')).filter(pending);
      // Current-writer transport (including an acknowledged live prefix) is
      // exclusive. After a disconnect or writer handoff only manual sends in
      // other conversations can proceed. Automatic work waits for all receipts.
      const exclusive=operation==='summary'||d.trigger==='proactive';
      if(waiting.some(r=>exclusive || r.writerFence===meta.writerFence && this.liveRequest===r.requestId) ||
          pendingChat(waiting,g.groupId,d.gathering_id))throw Error('subject_generation_busy');
      if(g.summaryThroughSeq!==d.summary_through_seq||(operation==='summary'&&(snapshot.dayContext?.continuity_decision||d.continuity_decision)!=='start_today'&&g.summary!==d.history_summary))throw Error('summary_changed');
      const now=stamp(),record={requestId:d.request_id,groupId:g.groupId,operation,snapshot:clone(snapshot),phase:'pending',
        historyEpoch:meta.historyEpoch,groupEpoch:g.epoch,membershipRevision:g.membershipRevision,writerFence:meta.writerFence,
        committedSequences:[],usage:null,errorCode:'',createdAt:now,updatedAt:now};
      if(operation==='chat'){
        if (imageAttached) record.imageAttached = true;
        // Keep local presentation out of signed snapshots. Adding a voice later
        // must never convert older text or schedule synthesis on recovery.
        if(d.communication_channel==='text' && voiceMembers.length)
          record.voiceMembers=g.members.filter(id=>voiceMembers.includes(id));
        if(g.nextRoundSeq!==d.round_seq)throw Error('invalid_group_history');
        if(d.trigger==='proactive')record.beforeInvite={lastMessageAt:g.lastMessageAt,updatedAt:g.updatedAt};
        await t.put('group_messages',{id:d.request_id+':-1',groupId:g.groupId,seq:g.nextSeq++,roundSeq:g.nextRoundSeq++,channel:d.communication_channel,
          role:'user',characterId:null,contentBlocks:clone(d.content_blocks),...(d.trigger ? {trigger:d.trigger} : {}),...(d.quote ? {quote:clone(d.quote)} : {}),requestId:d.request_id,utteranceIndex:-1,status:'final',createdAt:now});
        if (!d.trigger || d.trigger === 'user') {
          const channel = d.communication_channel;
          if (g.drafts && (!ownsDraft || ownsDraft())) delete g.drafts[channel];
        }
        g.lastMessageAt=now;g.updatedAt=now;await t.put('groups',g);
      }
      await t.put('group_records',record);
      this.liveRequest=record.requestId;
      return record;
    });
  }
  async adopt(requestId) {
    return this.transaction(true,async t=>{const meta=await this.guard(t),r=await t.get('group_records',requestId);if(!r)throw Error('request_result_unavailable');
      if(r.imported===true)throw Error('group_backup_imported');
      if(!pending(r))return r;
      if(r.historyEpoch!==meta.historyEpoch)throw Error('history_busy');r.writerFence=meta.writerFence;r.phase='recovering';r.updatedAt=stamp();await t.put('group_records',r);return r;});
  }
  // A user acknowledged a terminal error in a specific, just-read row.
  // Keep the failed request and its accounting intact. Existing readers
  // understand expired as history with neither replay nor resend actions.
  async retainFailure(token,current) {
    return this.transaction(true,async t=>{
      await this.guard(t,token);
      const r=await t.get('group_records',token.requestId), group=await t.get('groups',token.groupId);
      if(!r || !group || r.operation!=='chat' || r.phase!=='recovering' || r.imported || r.stopped ||
          !r.errorCode || !r.usage?.provider_calls || r.committedSequences.length ||
          r.groupEpoch!==group.epoch || r.membershipRevision!==group.membershipRevision ||
          JSON.stringify(r)!==JSON.stringify(token))return false;
      const rows=t.byRequest ? await t.byRequest(r.requestId) : (await t.all('group_messages')).filter(m=>m.requestId===r.requestId);
      if(rows.length!==1 || rows[0].role!=='user' || rows[0].groupId!==r.groupId || this.liveRequest || !current())return false;
      r.phase='expired';
      r.updatedAt=stamp();
      await t.put('group_records',r);
      return true;
    });
  }
  async commit(token,utterances=[],{terminal=null,phase=null,errorCode='',sequences=[],usage=null}={}) {
    return this.transaction(true,async t=>{
      await this.guard(t,token);const g=await t.get('groups',token.groupId),r=await t.get('group_records',token.requestId);
      if(!g||!r||g.epoch!==token.groupEpoch||r.writerFence!==token.writerFence||JSON.stringify(r.snapshot)!==JSON.stringify(token.snapshot))return {applied:false};
      if(!pending(r))return {applied:false,record:r,group:g};
      if(phase || terminal&&!terminal.in_progress)this.releaseTransport(token);
      // A recovery response started before a stop may arrive after its acknowledgment.
      if(r.stopped&&terminal&&terminal.disposition!=='stopped')return {applied:false,record:r,group:g};
      const current=g.membershipRevision===token.membershipRevision,appended=[];
      // Two devices may offer the same invitation. A confirmed pre-admission
      // refusal must not upload a fictitious blank message and a failed round.
      // Never discard an ambiguous outcome, a usage receipt or a delivered line.
      const noCall = !usage || (usage.provider_calls===0 && usage.accounting_status==='no_call' && !usage.calls?.length);
      if(current && r.beforeInvite && phase==='failed' && noCall && !r.usage && !r.committedSequences.length &&
          ['rate_limit_exceeded','proactive_quiet','proactive_messages_disabled','record_session_changed','group_day_changed'].includes(errorCode)){
        const marker=await t.get('group_messages',r.requestId+':-1');
        if(marker?.trigger==='proactive' && !marker.contentBlocks.length && marker.seq+1===g.nextSeq &&
            marker.roundSeq+1===g.nextRoundSeq && g.updatedAt===r.createdAt){
          g.nextSeq--;g.nextRoundSeq--;
          Object.assign(g,r.beforeInvite);
          await t.delete('group_messages',marker.id);
          await t.delete('group_records',r.requestId);
          await t.put('groups',g);
          return {applied:true,appended:[],group:g};
        }
      }
      if(terminal || utterances.length)delete r.beforeInvite;
      r.updatedAt=stamp();r.committedSequences=[...new Set([...r.committedSequences,...sequences])].sort((a,b)=>a-b);
      if(phase){r.phase=phase;r.errorCode=errorCode;if(usage)r.usage=clone(usage);}
      if(terminal){r.phase=terminal.in_progress?'recovering':'committed';r.usage=clone(terminal.usage);r.errorCode=current?'':'membership_changed';
        if(terminal.disposition==='stopped')r.stopped=true;}
      // An older meeting or summary may settle after a different conversation
      // has already established today's segment. Keep its own usage and day.
      const receiptDay=terminal?.site_day||r.snapshot.dayContext?.expected_site_day;
      const staleDay=Boolean(receiptDay && g.siteDay && (receiptDay<g.siteDay ||
        receiptDay===g.siteDay && g.segmentId && terminal?.segment_id && terminal.segment_id!==g.segmentId));
      if(current && terminal && !terminal.in_progress && terminal.site_day && terminal.segment_id){
        const d=r.snapshot.envelope[r.operation];
        r.siteDay=terminal.site_day;r.segmentId=terminal.segment_id;
        if(!staleDay && g.siteDay!==r.siteDay &&
            (r.snapshot.dayContext?.continuity_decision||d.continuity_decision)==='start_today'){
          g.segmentStartDay=r.siteDay;
          if(r.operation==='chat'){g.summary='';g.summaryThroughSeq=0;}
        }
        if(!staleDay){g.siteDay=r.siteDay;g.segmentId=r.segmentId;}
      }
      if(current&&terminal?.member_memories&&!terminal.in_progress&&r.operation==='chat'&&Object.keys(terminal.member_memories).length)
        r.pendingMemories=clone(terminal.member_memories);
      if(current&&r.operation==='chat'){
        const d=r.snapshot.envelope.chat;
        for(const u of utterances){
          const id=r.requestId+':'+u.utterance_index, prior=await t.get('group_messages',id);
          if(prior){
            if(prior.characterId!==u.character_id || prior.contentBlocks.length!==u.content_blocks.length
              ||prior.contentBlocks.some((b,i)=>!sameBlock(b,u.content_blocks[i]))||!samePerformance(prior.performance,u.performance))throw Error('invalid_response');
            continue;
          }
          appended.push(u);
        }
        const slot=appended.length && await reserveLines(t,g,r,appended);
        for(const u of appended){
          const id=r.requestId+':'+u.utterance_index;
          const voice=u.voice_proof&&r.voiceMembers?.includes(u.character_id);
          const bubbles=d.communication_channel==='text'?(voice?1:bubbleCount(u.content_blocks)):0;
          await t.put('group_messages',{id,groupId:g.groupId,seq:slot.seq++,roundSeq:slot.roundSeq,channel:d.communication_channel,
            role:'character',characterId:u.character_id,contentBlocks:clone(u.content_blocks),...(u.performance?{performance:clone(u.performance)}:{}),...(u.voice_proof?{voiceProof:u.voice_proof}:{}),
            ...(voice?{replyAs:'voice'}:{}),...(bubbles&&bubbles<=8?{bubbles}:{}),
          requestId:r.requestId,utteranceIndex:u.utterance_index,status:terminal?.disposition==='complete'?'final':'partial',createdAt:stamp()});
        }
        if(terminal)for(const m of await (t.byRequest?t.byRequest(r.requestId):t.all('group_messages')))if(m.requestId===r.requestId&&m.role==='character'){
          if(terminal.utterances&&m.utteranceIndex>=terminal.utterances.length)throw Error('invalid_response');
          m.status=terminal.disposition==='complete'?'final':'partial';await t.put('group_messages',m);
        }
        if(utterances.length){g.updatedAt=stamp();g.lastMessageAt=g.updatedAt;}
      }
      if(current&&terminal&&r.operation==='summary'){
        const d=r.snapshot.envelope.summary;
        if(!staleDay&&g.summaryThroughSeq===d.summary_through_seq&&((r.snapshot.dayContext?.continuity_decision||d.continuity_decision)==='start_today'||g.summary===d.history_summary)&&terminal.summary_through_seq===d.target_through_seq){g.summary=terminal.summary;g.summaryThroughSeq=terminal.summary_through_seq;}
        else r.errorCode='summary_changed';
      }
      await t.put('groups',g);await t.put('group_records',r);return {applied:current,appended,record:r,group:g};
    });
  }
  async finishMemoryDelivery(record) {
    return this.transaction(true,async t=>{
      await this.guard(t);const current=await t.get('group_records',record.requestId);
      if(current?.groupEpoch!==record.groupEpoch || !current.pendingMemories)return;
      delete current.pendingMemories;await t.put('group_records',current);
    });
  }
  /** Fill in what this device lacks. The same file can be read again without making copies. */
  async restoreBackup(input) {
    const {backup,counts}=parseGroupBackup(input),importedAt=stamp(),phases=new Map(backup.rounds.map(r=>[r.requestId,r.phase]));
    await this.transaction(false,t=>this.backupGuard(t));
    for(const group of backup.groups){
      const known=await this.state(group.groupId),old=known.groups.some(g=>g.groupId===group.groupId),have=new Set([...known.messages.map(m=>m.id),...known.records.map(r=>r.requestId)]);
      // A round that had failed stays incomplete, whatever its saved lines say.
      const messages=backup.messages.filter(m=>m.groupId===group.groupId&&!have.has(m.id)).map(m=>m.role!=='character'?m:
        {...m,imported:true,...(phases.get(m.requestId)!=='committed'?{status:'partial'}:{})});
      // Restored history is never an executable operation or a charging receipt.
      const records=backup.rounds.filter(r=>r.groupId===group.groupId&&!have.has(r.requestId)).map(r=>({requestId:r.requestId,groupId:r.groupId,operation:'chat',phase:'committed',imported:true,
        importedPhase:r.phase,importedAt,createdAt:r.createdAt,updatedAt:r.updatedAt}));
      if(old&&!messages.length)continue;
      await this.applyCloud(group.groupId,{group:old?null:{...group,epoch:uuid(),membershipRevision:0},messages,records});
    }
    return counts;
  }
  /** Rows from the visitor's own cloud copy. Returns them as they were stored. */
  async applyCloud(groupId,{group=null,messages=[],records=[],incoming=new Set()}) {
    return this.transaction(true,async t=>{
      const meta=await this.guard(t),old=await t.get('groups',groupId),own=(await t.all('group_messages')).filter(m=>m.groupId===groupId);
      const rows=new Map([...own,...messages].map(m=>[m.id,clone(m)])),lines=[...rows.values()];
      const clash=new Set(lines.map(m=>m.seq)).size!==lines.length;
      if(clash){
        // Two devices talked at the same time and used the same numbers. Time decides, the same way on every device.
        const rounds=new Map();
        for(const m of lines){if(!rounds.has(m.requestId))rounds.set(m.requestId,[]);rounds.get(m.requestId).push(m);}
        const began=round=>round.reduce((first,m)=>m.createdAt<first?m.createdAt:first,round[0].createdAt);
        let seq=0,roundSeq=0;
        for(const round of [...rounds.values()].sort((a,b)=>began(a).localeCompare(began(b))||a[0].requestId.localeCompare(b[0].requestId))){
          roundSeq++;
          for(const m of round.sort((a,b)=>a.utteranceIndex-b.utteranceIndex))Object.assign(m,{seq:++seq,roundSeq});
        }
        for(const m of own)await t.delete('group_messages',m.id);
        for(const m of lines)await t.put('group_messages',m);
      }else for(const m of messages)await t.put('group_messages',m);
      let next=old;
      const arrivals=[];
      if(group||old){
        next={...(group?{...clone(group),drafts:old?.drafts||{}}:old)};
        next.nextSeq=Math.max(0,...lines.map(m=>m.seq))+1;next.nextRoundSeq=Math.max(0,...lines.map(m=>m.roundSeq))+1;
        // Sequence numbers can move during a merge. Preserve read state by ID.
        const known=new Set(own.map(m=>m.id)),earlier=new Set(old?.drafts?.unreadCarry);
        const unread=new Set(own.filter(m=>m.seq>(old?.lastReadSeq||0)||earlier.has(m.id)).map(m=>m.id));
        const imported=new Set(records.filter(r=>r.imported).map(r=>r.requestId));
        const received=lines.filter(m=>m.role==='character'&&m.channel==='text'&&bubbleCount(m.contentBlocks));
        let readThrough=0;
        for(const m of received){
          if(incoming.has(m.id)&&!known.has(m.id)&&!imported.has(m.requestId)&&next.members.includes(m.characterId)
              &&!next.createdFromGathering&&!(await t.get('group_records',m.requestId))?.imported){
            unread.add(m.id);
            if(!next.muted)arrivals.push(m);
          }
          if(!unread.has(m.id))readThrough=Math.max(readThrough,m.seq);
        }
        const pending=received.filter(m=>unread.has(m.id));
        next.lastReadSeq=Math.min(next.nextSeq,...pending.filter(m=>m.seq>readThrough).map(m=>m.seq))-1;
        carry(next,pending.filter(m=>m.seq<=next.lastReadSeq).map(m=>m.id));
        if(clash){next.summary='';next.summaryThroughSeq=0;}
        await t.put('groups',next);
      }
      const kept=[];
      for(const record of records){
        const mine=await t.get('group_records',record.requestId);
        // The device that asked keeps its own, fuller record.
        if(!mine)await t.put('group_records',{committedSequences:[],usage:null,errorCode:'',...clone(record),historyEpoch:meta.historyEpoch,writerFence:meta.writerFence});
        kept.push(mine||record);
      }
      return {group:group?next:null,messages:messages.map(m=>rows.get(m.id)),records:kept,arrivals};
    });
  }
  /** Another device cleared this group: only what is named in `keep` stays. */
  async clearCloud(groupId,keep) {
    return this.transaction(true,async t=>{
      await this.guard(t);let gone=0;
      for(const [name,prefix] of [['group_messages','m:'],['group_records','r:']])for(const row of await t.all(name)){
        if(row.groupId!==groupId||keep.has(prefix+row[KEYS[name]])||pending(row))continue;
        await t.delete(name,row[KEYS[name]]);gone++;
      }
      const group=await t.get('groups',groupId);
      if(!keep.has('group')&&group){await t.delete('groups',groupId);gone++;}
      else if(group?.drafts?.unreadCarry){carry(group,group.drafts.unreadCarry.filter(id=>keep.has('m:'+id)));await t.put('groups',group);}
      return gone;
    });
  }
  async beginClearAll() {return this.transaction(true,async t=>{const m=await this.guard(t,null,{allowPending:true});m.clearPending=true;m.historyEpoch++;await t.put('group_meta',m);return m;});}
  async finishClearAll(clearSingle) {
    const meta=await this.transaction(false,t=>t.get('group_meta','global'));if(!meta.clearPending)return;
    const token={writerFence:meta.writerFence,historyEpoch:meta.historyEpoch};
    if(this.clearOperation?.writerFence===token.writerFence&&this.clearOperation.historyEpoch===token.historyEpoch)return this.clearOperation.promise;
    const check=async t=>{const m=await this.guard(t,token,{allowPending:true});if(!m.clearPending)throw Error('history_busy');return m;};
    const operation={...token};
    operation.promise=(async()=>{
      await this.transaction(true,async t=>{await check(t);for(const n of STORES.filter(n=>n!=='group_meta'))await t.clear(n);});
      // The host must recheck this fixed token after opening the main database,
      // then use its own writer/lease guard in the destructive main transaction.
      await clearSingle(()=>this.transaction(false,check));
      return this.transaction(true,async t=>{const m=await check(t);m.clearPending=false;await t.put('group_meta',m);});
    })();
    this.clearOperation=operation;
    try{return await operation.promise;}finally{if(this.clearOperation===operation)this.clearOperation=null;}
  }
  close(){this.releaseWriter();this.db?.close();}
}
