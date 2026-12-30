async ({modules, base, outfit, cid}) => {
  const {createWebGLRenderer} = await import(modules.webgl);
  const {createApprovedSource} = await import(modules['approved-source']);
  const {loadLook} = await import(modules['wardrobe-source']);
  const {EXPRESSIONS,StageModel} = await import(modules.model);
  const {default:spine} = await import('/spine-stage/spine-webgl-3.8.95.mjs');
  const source = createApprovedSource(), ac = new AbortController(), look = outfit?.id || 'default';
  const asset = outfit ? await loadLook(new URL(base, location.origin).href, outfit, cid, 2048, ac.signal)
    : await source.loadAssets(cid, 2048, ac.signal);
  const {entry, rules} = await asset.loadReaction();
  const size = 256, canvas = document.createElement('canvas');
  canvas.style.cssText = 'width:256px;height:256px;display:block';
  document.body.append(canvas);
  // A non-silent synthetic PCM segment and a silent segment drive the existing binary speaking input.
  const audio = new OfflineAudioContext(1, 8000, 8000), oscillator = audio.createOscillator();
  oscillator.connect(audio.destination); oscillator.start(.5); oscillator.stop(.8);
  const samples = (await audio.startRendering()).getChannelData(0);
  const speech = [0, 4000].map(i=>samples.subarray(i,i+1200).some(x=>Math.abs(x)>.01));
  if(speech[0] || !speech[1])throw Error('synthetic audio');
  // Exercise the real event path separately from the frozen review clock. Delay a
  // descriptor past a full action, then repeat the same expression and interrupt it.
  async function liveCheck() {
    let release;
    const slow=new Promise(resolve=>{release=resolve;});
    const target=asset.manifest?.states?.surprised?.descriptor;
    const loaded=target?{...asset,json:async(file,...args)=>{
      if(file===target)await slow;
      return asset.json(file,...args);
    }}:asset;
    const surface=canvas.cloneNode();
    document.body.append(surface);
    const r=await createWebGLRenderer({canvas:surface,spine,assets:[loaded],signal:ac.signal,onLost:()=>{throw Error('lost');}});
    const stage=new StageModel({mode:'single',characterIds:[cid]});
    const scope={sceneKey:'synthetic',epoch:1};
    stage.setParticipants({...scope,characterIds:[cid]});
    const event=(key,motion,live=true)=>({...scope,characterId:cid,requestId:key,utteranceIndex:0,
      expressionState:'surprised',stageMotion:motion,live});
    const read=()=>r.inspect().animation[0];
    function draw(dt) { r.draw(dt,stage.snapshot(),1); return read(); }
    async function until(condition) {
      for(let i=0;i<1000;i++) {
        if(condition(read()))return;
        await new Promise(resolve=>setTimeout(resolve,5));
      }
      throw Error('live handoff');
    }
    try {
      draw(0);
      await until(value=>value.reactionReady);
      const first=event('one','startle');
      stage.present(first);draw(.01);
      if(target)draw(.74);
      release();
      await until(value=>value.expression==='surprised');
      const revealed=draw(.08);
      const duplicate=stage.present(first);
      const repeated=event('two','startle');
      stage.present(repeated);stage.setSpeaking({...repeated,speaking:speech[1]});
      const second=draw(.08);
      const third=event('three','lean_in');
      stage.present(third);stage.setSpeaking({...repeated,speaking:true});
      const changed=draw(.18);
      stage.paused=true;draw(.12);
      stage.paused=false;
      const resumed=draw(.04);
      stage.present(event('reenter','recoil',false));
      const history=draw(.12);
      return {motionTime:revealed.motionTime,ready:revealed.reactionBones,
        duplicateRejected:duplicate.reason==='duplicate',
        repeated:second.motionTime===.08 && second.speaking && second.reactionBones,
        interrupted:changed.motion==='lean_in' && !changed.speaking && changed.motionTime===.18,
        quietResume:resumed.motion==='none' && history.motion==='none' && !history.speaking};
    } finally {release();stage.dispose();r.dispose();surface.remove();}
  }
  const live=await liveCheck();
  const rows=[], similar=[], holds=[], sheet=document.createElement('canvas'), ctx=sheet.getContext('2d');
  sheet.width=6*size;sheet.height=6*size;
  ctx.fillStyle='#eef2f2';ctx.fillRect(0,0,sheet.width,sheet.height);
  const scene = spine.webgl.SceneRenderer.prototype, draw = scene.drawSkeleton;
  let anchor, isolate=true, layers;
  // Diagnostics only. Re-express world matrices in the first head frame to remove torso travel.
  // Do not change local poses, UVs, per-slot colors, deforms, the controller or the renderer under test.
  scene.drawSkeleton = function(s, ...args) {
    const head=s.findBone('tou3'), l=s.findBone('yan_l7'), r=s.findBone('yan_r10');
    const {a,b,c,d,worldX:x,worldY:y}=head, det=a*d-b*c;
    const saved=s.bones.map(q=>[q.a,q.b,q.c,q.d,q.worldX,q.worldY]);
    const hidden=[];
    if (!anchor) {
      const gain=86/Math.hypot(l.worldX-r.worldX,l.worldY-r.worldY);
      anchor={a:a*gain,b:b*gain,c:c*gain,d:d*gain,x:128+(x-(l.worldX+r.worldX)/2)*gain,
        y:144+(y-(l.worldY+r.worldY)/2)*gain};
    }
    const u=(anchor.a*d-anchor.b*c)/det,v=(anchor.b*a-anchor.a*b)/det,
      w=(anchor.c*d-anchor.d*c)/det,z=(anchor.d*a-anchor.c*b)/det;
    for(const q of s.bones) {
      const {a,b,c,d,worldX,worldY}=q;
      Object.assign(q,{a:u*a+v*c,b:u*b+v*d,c:w*a+z*c,d:w*b+z*d,
        worldX:anchor.x+u*(worldX-x)+v*(worldY-y),worldY:anchor.y+w*(worldX-x)+z*(worldY-y)});
    }
    layers={eye:0,brow:0,rest:0,talk:0};
    for(const slot of s.slots) {
      const name=slot.data.name, bone=slot.bone.data.name;
      const key=/meimao|_mei_[lr]/.test(name)?'brow':/jiemao|yanpi|^yan_[lr]/.test(name)?'eye':
        bone==='close_bone'?'rest':bone==='talk_bone'?'talk':null;
      if(key && slot.attachment && slot.color.a>.15)layers[key]++;
      if(!key && isolate){hidden.push([slot,slot.color.a]);slot.color.a=0;}
    }
    try {return draw.call(this,s,...args);}
    finally {
      for(const [slot,a] of hidden)slot.color.a=a;
      s.bones.forEach((q,i)=>{[q.a,q.b,q.c,q.d,q.worldX,q.worldY]=saved[i];});
    }
  };
  const renderer=await createWebGLRenderer({canvas,spine,assets:[asset],signal:ac.signal,reviewClock:true,
    reviewReaction:{characters:{[cid]:entry},rules},onLost:()=>{throw Error('lost');}});
  const gl=canvas.getContext('webgl');
  function count(first,second){
    let changed=0;
    for(let i=0;i<first.length;i+=4) {
      if(Math.abs(first[i]-second[i])+Math.abs(first[i+1]-second[i+1])+
          Math.abs(first[i+2]-second[i+2])+Math.abs(first[i+3]-second[i+3])>36)changed++;
    }
    return changed;
  }
  try {
    for(const state of EXPRESSIONS) {
      if(!outfit)await renderer.prepareReview(cid,state,{stageMotion:'startle'});
      const pose=(asset.manifest?.states[state]?.duration||0)+.62;
      let speaking=false;
      function frame(motion,time,dt=0,cell=null) {
        isolate=cell===null;
        renderer.draw(dt,{paused:false,reviewTime:time,reviewPoseTime:pose,characters:[{
          characterId:cid,expressionState:state,stageMotion:motion,live:true,eventKey:state,speaking
        }]},1);
        if(!isolate) {
          const [col,row]=cell;
          ctx.drawImage(canvas,col*size,row*size);
          ctx.fillStyle='#182c39';ctx.fillRect(col*size,row*size,size,19);
          ctx.fillStyle='#fff';ctx.font='13px sans-serif';
          ctx.fillText([state,motion,speaking?'audio':'mute',col%3===0?'before':col%3===1?'peak':'held'].join(' '),
            col*size+5,row*size+14);
          return;
        }
        const pixels=new Uint8Array(size*size*4);
        gl.readPixels(0,0,size,size,gl.RGBA,gl.UNSIGNED_BYTE,pixels);
        if(gl.getError()!==gl.NO_ERROR)throw Error('frame');
        return pixels;
      }
      frame('none',0,.32);
      const held=frame('none',0,.06);
      for(const old of holds)similar.push({a:old.state,b:state,pixels:count(old.held,held)});
      holds.push({state,held});
      for(speaking of speech) {
        frame('none',0);
        for(const motion of Object.keys(rules)){
          const {attack,releaseStart,end}=entry.timing[motion];
          const mid=(attack+releaseStart)/2;
          const before=frame(motion,0), peak=frame(motion,mid), active=layers, after=frame(motion,end+.1);
          rows.push({state,motion,speaking,overlay:rules[motion][state].standard,peak:count(before,peak),
            held:count(before,after),active,restored:layers});
          const row=['neutral/startle','happy/lean_in','surprised/startle','confused/recoil',
            'concerned/tremble','angry/startle'].indexOf(state+'/'+motion);
          if(row>=0) [0,mid,end+.1].forEach((t,i)=>frame(motion,t,0,[i+(speaking?3:0),row]));
        }
      }
    }
    return {look,live,rows,similar:similar.sort((a,b)=>a.pixels-b.pixels).slice(0,10),sheet:sheet.toDataURL().split(',')[1]};
  } finally { scene.drawSkeleton=draw;renderer.dispose();source.dispose();ac.abort();canvas.remove(); }
}
