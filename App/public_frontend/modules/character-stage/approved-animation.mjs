// Spine 3.8 consumes these sections in this order. Compile small groups of timelines
// while retaining the original order, attachment references, durations and event ordering.
function* animationParts(raw) {
  for(const section of ['slots','bones','ik','transform','path']) {
    const entries=Object.entries(raw[section]||{});
    for(let i=0;i<entries.length;i+=8)yield {[section]:Object.fromEntries(entries.slice(i,i+8))};
  }
  for(const [skin,slots] of Object.entries(raw.deform||{})) {
    for(const [slot,attachments] of Object.entries(slots)){
      for(const [name,keys] of Object.entries(attachments))yield {deform:{[skin]:{[slot]:{[name]:keys}}}};
    }
  }
  const order=raw.drawOrder||raw.draworder;
  if(order)yield {drawOrder:order};
  if(raw.events)yield {events:raw.events};
}

export function* readApprovedAnimation(spine,reader,data,name,raw) {
  const timelines=[];
  let duration=0;
  for(const part of animationParts(raw)){
    reader.readAnimation(part,name,data);
    const compiled=data.animations.pop();
    timelines.push(...compiled.timelines);
    duration=Math.max(duration,compiled.duration);
    yield;
  }
  data.animations.push(new spine.Animation(name,timelines,duration));
}
