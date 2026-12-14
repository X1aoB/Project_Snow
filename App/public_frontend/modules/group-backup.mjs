// Independent, plaintext group history format. No database, network or request snapshots.
import {EXPRESSIONS,MOTIONS} from './character-stage/model.mjs';

export const MAX_BACKUP_BYTES=20*1024*1024;
export const GROUP_BACKUP_FORMAT='project-snow-group-backup';
export const GROUP_BACKUP_LIMITS=Object.freeze({bytes:MAX_BACKUP_BYTES,groups:1000,messages:100000,rounds:50000,depth:12,nodes:2000000});
const UUID=/^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const CHARACTER=/^[0-9a-f]{12}$/;
const PHASES=['committed','failed','expired'];
const GROUP_FIELDS=['groupId','title','members','formerMembers','createdAt','updatedAt','lastMessageAt','summary','summaryThroughSeq'];
const MESSAGE_FIELDS=['id','groupId','seq','roundSeq','channel','role','characterId','contentBlocks','requestId','utteranceIndex','status','createdAt'];
const ROUND_FIELDS=['requestId','groupId','roundSeq','phase','createdAt','updatedAt'];
const fail=(code='invalid_group_backup')=>{throw Error(code);};
const require=value=>{if(!value)fail();};
const plain=value=>value!==null&&typeof value==='object'&&(Object.getPrototypeOf(value)===Object.prototype||Object.getPrototypeOf(value)===null);
const integer=(value,min,max)=>Number.isSafeInteger(value)&&value>=min&&value<=max;
const id=value=>typeof value==='string'&&UUID.test(value);
const pick=(value,fields)=>{require(plain(value));return Object.fromEntries(fields.map(key=>[key,value[key]]));};
function keys(value,required,optional=[]){
  require(plain(value));const allowed=new Set([...required,...optional]);
  require(required.every(key=>Object.hasOwn(value,key))&&Object.keys(value).every(key=>allowed.has(key)));
}
function text(value,max,empty=false){
  require(typeof value==='string'&&value.length<=max*2&&!value.includes('\0'));
  require([...value].length<=max&&(empty||Boolean(value.trim())));return value;
}
function date(value){
  require(typeof value==='string'&&/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{3})?Z$/.test(value));
  const timestamp=Date.parse(value);require(Number.isFinite(timestamp));
  require(new Date(timestamp).toISOString()===(value.includes('.')?value:value.replace('Z','.000Z')));
}
function boundedBytes(value){
  if(value.length>MAX_BACKUP_BYTES||new TextEncoder().encode(value).length>MAX_BACKUP_BYTES)fail('group_backup_too_large');
}
function copyJson(value){
  let nodes=0;const stack=new Set();
  function copy(item,depth){
    if(++nodes>GROUP_BACKUP_LIMITS.nodes||depth>GROUP_BACKUP_LIMITS.depth)fail('group_backup_too_large');
    if(item===null||typeof item==='boolean')return item;
    if(typeof item==='string'){if(item.length>MAX_BACKUP_BYTES)fail('group_backup_too_large');return item;}
    if(typeof item==='number'){require(Number.isFinite(item));return item;}
    require(Array.isArray(item)||plain(item));require(!stack.has(item));stack.add(item);
    const own=Reflect.ownKeys(item);
    require(own.every(key=>typeof key==='string'&&!['__proto__','prototype','constructor'].includes(key)
      &&Object.hasOwn(Object.getOwnPropertyDescriptor(item,key),'value')));
    let result;
    if(Array.isArray(item)){
      if(item.length>GROUP_BACKUP_LIMITS.messages)fail('group_backup_too_large');
      require(own.length===item.length+1&&own.includes('length'));
      result=Array.from({length:item.length},(_,i)=>{require(Object.hasOwn(item,i));return copy(item[i],depth+1);});
    }else result=Object.fromEntries(own.map(key=>[key,copy(item[key],depth+1)]));
    stack.delete(item);return result;
  }
  return copy(value,0);
}

export function parseGroupBackup(input){
  if(typeof input==='string'){
    boundedBytes(input);try{input=JSON.parse(input);}catch{fail();}
  }
  const backup=copyJson(input);boundedBytes(JSON.stringify(backup));
  keys(backup,['format','version','exportedAt','groups','messages','rounds']);
  require(backup.format===GROUP_BACKUP_FORMAT&&[1,2].includes(backup.version));date(backup.exportedAt);
  for(const field of ['groups','messages','rounds']){
    require(Array.isArray(backup[field]));if(backup[field].length>GROUP_BACKUP_LIMITS[field])fail('group_backup_too_large');
  }
  const groups=new Map(),rounds=new Map(),messageIds=new Set(),allIds=new Set(),characters=new Set();
  for(const group of backup.groups){
    keys(group,GROUP_FIELDS,backup.version===2?['topic','pinned','muted','lastReadSeq','createdFromGathering']:[]);
    if('topic' in group)text(group.topic,100,true);
    for(const flag of ['pinned','muted','createdFromGathering'])if(flag in group)require(typeof group[flag]==='boolean');
    if('lastReadSeq' in group)require(integer(group.lastReadSeq,0,GROUP_BACKUP_LIMITS.messages));
    require(id(group.groupId)&&!allIds.has(group.groupId));allIds.add(group.groupId);
    text(group.title,80);text(group.summary,6000,true);date(group.createdAt);date(group.updatedAt);
    if(group.lastMessageAt!==null)date(group.lastMessageAt);
    require(integer(group.summaryThroughSeq,0,GROUP_BACKUP_LIMITS.rounds));
    require(Array.isArray(group.members)&&Array.isArray(group.formerMembers)&&group.members.length>=2);
    const ids=[...group.members,...group.formerMembers];require(new Set(ids).size===ids.length);
    for(const value of ids){require(typeof value==='string'&&CHARACTER.test(value));characters.add(value);}
    groups.set(group.groupId,{group,characters:new Set(ids),messages:[],rounds:[]});
  }
  for(const round of backup.rounds){
    keys(round,ROUND_FIELDS);require(id(round.requestId)&&!allIds.has(round.requestId));allIds.add(round.requestId);
    require(id(round.groupId)&&groups.has(round.groupId)&&integer(round.roundSeq,1,GROUP_BACKUP_LIMITS.rounds));
    require(PHASES.includes(round.phase)||backup.version===2&&round.phase==='stopped');date(round.createdAt);date(round.updatedAt);
    const entry={round,user:null,characters:[]};rounds.set(round.requestId,entry);groups.get(round.groupId).rounds.push(entry);
  }
  for(const message of backup.messages){
    keys(message,MESSAGE_FIELDS,backup.version===2?['performance','favorite','trigger','quote','voiceProof']:['performance']);
    if('voiceProof' in message)require(message.role==='character'&&/^[0-9a-f]{40}$/.test(message.voiceProof));
    if('favorite' in message)require(typeof message.favorite==='boolean');
    if('trigger' in message)require(message.role==='user'&&['user','proactive','continue'].includes(message.trigger));
    if(message.quote){keys(message.quote,['character_id','text']);text(message.quote.text,200);require(message.quote.character_id===null||CHARACTER.test(message.quote.character_id));}const group=groups.get(message.groupId),round=rounds.get(message.requestId);
    require(group&&round&&round.round.groupId===message.groupId&&round.round.roundSeq===message.roundSeq);
    require(integer(message.seq,1,GROUP_BACKUP_LIMITS.messages)&&['text','in_person'].includes(message.channel));
    require(['user','character'].includes(message.role)&&['final','partial'].includes(message.status));date(message.createdAt);
    require(message.id===message.requestId+':'+message.utteranceIndex&&!messageIds.has(message.id));messageIds.add(message.id);
    const user=message.role==='user';
    if(user){require(message.characterId===null&&message.utteranceIndex===-1&&message.status==='final'&&!round.user);round.user=message;}
    else {require(group.characters.has(message.characterId)&&integer(message.utteranceIndex,0,backup.version===2&&message.channel==='text'?21:2));round.characters.push(message);}
    const allowed=message.channel==='text'?(backup.version===2?['message','sticker']:['message']):['speech','action'];
    require(Array.isArray(message.contentBlocks)&&(message.contentBlocks.length>=1||user&&['proactive','continue'].includes(message.trigger))&&message.contentBlocks.length<=(user?8:allowed.length));
    let length=0;
    for(const block of message.contentBlocks){
      require(allowed.includes(block.type));
      if(block.type==='sticker'){keys(block,['type','asset_id'],['caption']);require(typeof block.asset_id==='string'&&/^[A-Za-z0-9][A-Za-z0-9_-]{5,63}$/.test(block.asset_id));
        if(block.caption!==undefined){text(block.caption,200,true);length+=[...block.caption].length;}}
      else {keys(block,['type','text']);text(block.text,2000);length+=[...block.text].length;}
    }
    require(message.contentBlocks.filter(block=>block.type==='sticker').length<=1);
    require(length<=(user||message.channel==='in_person'?2000:200));
    if(!user)require(new Set(message.contentBlocks.map(block=>block.type)).size===message.contentBlocks.length);
    if(Object.hasOwn(message,'performance')){
      require(!user&&message.channel==='in_person');keys(message.performance,['expression_state','stage_motion']);
      require(EXPRESSIONS.includes(message.performance.expression_state)&&MOTIONS.includes(message.performance.stage_motion));
    }
    group.messages.push(message);
  }
  for(const {group,messages,rounds:items} of groups.values()){
    messages.sort((a,b)=>a.seq-b.seq);items.sort((a,b)=>a.round.roundSeq-b.round.roundSeq);
    require(messages.every((message,i)=>message.seq===i+1));
    require(items.every((entry,i)=>entry.round.roundSeq===i+1));
    require(group.summaryThroughSeq<=items.length&&(group.summary||group.summaryThroughSeq===0));
    let seq=1;
    for(const entry of items){
      const {round,user,characters:spoken}=entry;require(user&&user.seq===seq);
      const maxSpoken=backup.version===2&&user.channel==='text'&&user.trigger!=='proactive'?Math.min(22,new Set([...group.members,...group.formerMembers]).size):3;
      spoken.sort((a,b)=>a.utteranceIndex-b.utteranceIndex);require(spoken.length<=maxSpoken);
      const counts=new Map();
      for(let i=0;i<spoken.length;i++){
        const message=spoken[i];require(message.utteranceIndex===i&&message.seq===seq+i+1&&message.channel===user.channel);
        const count=(counts.get(message.characterId)||0)+1;require(count<=(spoken.length<=3?2:1));counts.set(message.characterId,count);
      }
      require(round.roundSeq===user.roundSeq);seq+=spoken.length+1;
    }
    require(seq===messages.length+1);
  }
  backup.groups.sort((a,b)=>a.groupId.localeCompare(b.groupId));
  backup.rounds.sort((a,b)=>a.groupId.localeCompare(b.groupId)||a.roundSeq-b.roundSeq);
  backup.messages.sort((a,b)=>a.groupId.localeCompare(b.groupId)||a.seq-b.seq);
  return {backup,counts:{groups:backup.groups.length,messages:backup.messages.length,rounds:backup.rounds.length,characters:characters.size}};
}

export function buildGroupBackup(state){
  require(plain(state)&&Array.isArray(state.groups)&&Array.isArray(state.messages)&&Array.isArray(state.records));
  if(state.groups.length>GROUP_BACKUP_LIMITS.groups||state.messages.length>GROUP_BACKUP_LIMITS.messages)fail('group_backup_too_large');
  if(state.meta?.clearPending||state.records.some(record=>['pending','recovering'].includes(record?.phase)))fail('group_backup_pending');
  const users=new Map();for(const message of state.messages){
    require(plain(message)&&Array.isArray(message.contentBlocks));
    if(message.role==='user'){require(!users.has(message.requestId));users.set(message.requestId,message);}
  }
  for(const group of state.groups)require(plain(group)&&Array.isArray(group.members)&&Array.isArray(group.formerMembers));
  const extras=(obj,fields)=>Object.fromEntries(fields.filter(key=>Object.hasOwn(obj,key)).map(key=>[key,obj[key]]));
  const groupExtras=['topic','pinned','muted','lastReadSeq','createdFromGathering'],messageExtras=['favorite','trigger','quote','voiceProof'];
  const groups=state.groups.map(group=>({...pick(group,GROUP_FIELDS),...extras(group,groupExtras),members:[...group.members],formerMembers:[...group.formerMembers]}));
  const messages=state.messages.map(message=>({...pick(message,MESSAGE_FIELDS),
    ...extras(message,messageExtras),
    contentBlocks:message.contentBlocks.map(block=>block.type==='sticker'?{...pick(block,['type','asset_id']),...extras(block,['caption'])}:pick(block,['type','text'])),
    ...(message.performance!==undefined?{performance:pick(message.performance,['expression_state','stage_motion'])}:{})}));
  const rounds=[];
  for(const record of state.records){
    require(plain(record)&&PHASES.includes(record.phase)&&['chat','summary'].includes(record.operation));
    if(record.operation==='summary')continue;
    const user=users.get(record.requestId);require(user&&user.groupId===record.groupId);
    rounds.push({requestId:record.requestId,groupId:record.groupId,roundSeq:user.roundSeq,
      phase:record.imported===true?record.importedPhase:record.stopped?'stopped':record.phase,createdAt:record.createdAt,updatedAt:record.updatedAt});
  }
  const version=rounds.some(r=>r.phase==='stopped')||groups.some(g=>groupExtras.some(key=>key in g))||messages.some(m=>m.utteranceIndex>=3||messageExtras.some(key=>key in m)||m.contentBlocks.some(b=>b.type==='sticker'))?2:1;
  return parseGroupBackup({format:GROUP_BACKUP_FORMAT,version,exportedAt:new Date().toISOString(),groups,messages,rounds}).backup;
}
