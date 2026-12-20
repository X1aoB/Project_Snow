export function blockText(block) {
  return block.type === 'sticker' ? '［贴纸］' + (block.caption || '') : (block.text || '');
}

export function messageText(message) {
  return (message.contentBlocks || []).map(blockText).join('\n');
}

export function searchGroups(data, query, {groupId, favorites=false, nameOf=id=>id, userName='分析员'}={}) {
  const needle = (query || '').trim().normalize('NFKC').toLocaleLowerCase();
  const groups = new Map(data.groups.map(group => [group.groupId,group]));
  return data.messages.filter(message => (!groupId || message.groupId === groupId)
    && (!favorites || message.favorite) && groups.has(message.groupId)
    && (message.role === 'character' || message.contentBlocks?.length)).map(message => {
      const group = groups.get(message.groupId);
      const speaker = message.role === 'user' ? userName : nameOf(message.characterId);
      return {groupId:group.groupId, groupTitle:group.title, messageId:message.id, characterId:message.characterId,
        speaker, text:messageText(message), createdAt:message.createdAt, seq:message.seq};
    }).filter(hit => !needle || [hit.text,hit.speaker,hit.groupTitle].some(s=>s.normalize('NFKC').toLocaleLowerCase().includes(needle)))
    .sort((a,b)=>b.createdAt.localeCompare(a.createdAt) || b.seq-a.seq);
}

export function unreadMessages(group, messages) {
  if(group.muted) return [];
  const earlier=new Set(group.drafts?.unreadCarry);
  return messages.filter(message=>message.groupId===group.groupId && message.role==='character' &&
    (message.seq>(group.lastReadSeq||0)||earlier.has(message.id)));
}

// Keep offsets in the original string (including emoji) for chips, editing and history.
export function inlineMentions(text, ids, nameOf) {
  if (!text || !ids.length || !/[@＠]/.test(text)) return [];
  const names = ids.map(id => ({id,name:nameOf(id)})).filter(item => item.name)
    .sort((a,b) => b.name.length-a.name.length);
  const plain = text.replace(/“[^”]*”|「[^」]*」|『[^』]*』|"[^"]*"|《[^》]*》|‘[^’]*’/gu, quote => " ".repeat(quote.length));
  const result = [];
  for (const match of plain.matchAll(/[@＠]/gu)) {
    const start = match.index;
    if (start && /[\w@＠]/.test(plain[start-1])) continue;
    const found = names.find(item => plain.startsWith(item.name, start+1));
    if (found) result.push({id:found.id, start, end:start+1+found.name.length});
  }
  return result;
}

// Local UI shorthand only. The v2 wire and saved snapshots contain real IDs.
export const EVERYONE = "@all";
export function groupTags(text, members, nameOf) {
  return inlineMentions(text, [...members, EVERYONE], id => id === EVERYONE ? "所有人" : nameOf(id));
}
export function expandEveryone(tags, members, quote, round = 1) {
  const explicit = tags.map(t => t.id).filter(id => members.includes(id));
  const priority = [...explicit, ...(members.includes(quote) ? [quote] : [])];
  if (tags.some(t => t.id === EVERYONE)) {
    // Rotate the first speaker in a large group, preserving explicitly named members.
    const start = (Math.max(1, round) - 1) * 3 % Math.max(1, members.length);
    priority.push(...members.slice(start), ...members.slice(0, start));
  }
  return [...new Set(priority)];
}

export function mentionAt(text, caret) {
  const match = text.slice(0,caret).match(/(?:^|[^\w@＠])[@＠]([^\s@＠]*)$/u);
  if (!match) return null;
  return {start:caret-match[1].length-1,end:caret,query:match[1]};
}

export function downloadFile(blob, name) {
  const url=URL.createObjectURL(blob), link=document.createElement('a');
  link.href=url;link.download=name;document.body.append(link);link.click();link.remove();
  setTimeout(()=>URL.revokeObjectURL(url),1500);
}

export function transcript(group,messages,nameOf,userName='分析员') {
  const rows=messages.filter(m=>m.groupId===group.groupId && (m.role==='character'||m.contentBlocks.length));
  return [group.title,'',...rows.map(m=>{
    const speaker=m.role==='user'?userName:nameOf(m.characterId);
    return `[${new Date(m.createdAt).toLocaleString()}] ${m.channel==='in_person'?'小聚 · ':''}${speaker}\n${messageText(m)}\n`;
  })].join('\n');
}

export async function drawGroupCard(group,messages,nameOf,avatarSrc,userName="分析员",userAvatar=null) {
  await document.fonts?.ready;
  const entries=messages.filter(m=>m.contentBlocks.length);
  const canvas=document.createElement('canvas'), width=880, margin=42, column=125;
  const ctx=canvas.getContext('2d');
  if (!ctx || !entries.length) throw Error('invalid_group_history');
  const available=width-column-margin-42;
  ctx.font='27px sans-serif';
  const lines=value=>{
    const output=[];let line='';
    for (const char of Array.from(value)) {
      if (char==='\n' || line && ctx.measureText(line+char).width>available) {
        output.push(line);line='';
      }
      if(char!=='\n')line+=char;
    }
    output.push(line);return output;
  };
  const rows=entries.map(message=>({message,lines:lines(messageText(message))}));
  canvas.width=width;canvas.height=144+rows.reduce((sum,r)=>sum+76+36*r.lines.length,0);
  ctx.fillStyle='#f0f5fa';ctx.fillRect(0,0,width,canvas.height);ctx.fillStyle='#19324b';
  ctx.font='bold 32px sans-serif';ctx.fillText(group.title,margin,60,width-2*margin);
  ctx.font='20px sans-serif';ctx.fillText('小吉终端 · 通讯器',margin,97);
  let top=125;
  for (const {message,lines} of rows) {
    const who=message.role==='user'?userName:nameOf(message.characterId);
    const picture=message.role==="user"?userAvatar:message.characterId&&avatarSrc?.(message.characterId);
    const src=typeof picture==="string"?picture:picture?.src;
    ctx.fillStyle='#ffffff';ctx.fillRect(margin,top,width-margin*2,60+lines.length*36);
    if(src) {
      const url=new URL(src,location.href);
      if(url.origin===location.origin) {
        const image=new Image();image.src=url.href;
        try {
          await image.decode();
          ctx.save();
          const x=margin+40,y=top+40,size=58*(picture.portrait_scale||1);
          ctx.beginPath();ctx.arc(x,y,29,0,Math.PI*2);ctx.clip();
          ctx.drawImage(image,x+(picture.frameX||0)*58-size/2,y+(picture.frameY||0)*58-size/2,size,size);
          ctx.restore();
        } catch { /* The text still identifies the speaker without a portrait. */ }
      }
    }
    ctx.fillStyle='#38566f';ctx.font='bold 21px sans-serif';ctx.fillText(who,column,top+31,available);
    ctx.fillStyle='#172a3c';ctx.font='27px sans-serif';
    lines.forEach((line,index)=>ctx.fillText(line,column,top+67+index*36,available));
    top+=76+lines.length*36;
  }
  const blob=await new Promise(resolve=>canvas.toBlob(resolve,'image/png'));
  if(!blob)throw Error('history_storage_required');
  return blob;
}
