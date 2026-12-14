import { EXPRESSIONS } from './modules/model.mjs';
import { createWebGLRenderer, loadSpine } from './modules/webgl.mjs';

export async function reviewExpressions({ characters, source, host, results }) {
  const spine = await loadSpine(), rows = [], sheets = [];
  for (const c of characters) {
    results.textContent = `固定帧草案核对：${c.gameId}`;
    const canvas = document.createElement('canvas'); canvas.style.cssText='width:249px;height:512px'; host.replaceChildren(canvas);
    const sheet=document.createElement('canvas');sheet.width=1494;sheet.height=3180;
    const ctx=sheet.getContext('2d');ctx.fillStyle='#15212b';ctx.fillRect(0,0,sheet.width,sheet.height);
    let renderer;
    try {
      const signal=new AbortController().signal, asset=await source.load(c.characterId,1024,signal);
      renderer=await createWebGLRenderer({canvas,assets:[asset],signal,spine,onLost(){}});
      let turn=0;
      for(const expressionState of EXPRESSIONS) {
        const v={characterId:c.characterId,expressionState,eventKey:`fixed-${++turn}`,live:true,stageMotion:'none',speaking:true};
        for(const speaking of [true,false]) {
          v.speaking=speaking; renderer.draw(speaking?0.8:0.2,{characters:[v]},1);
          const inspect=renderer.inspect(), a=inspect.animation[0];
          const closed=a.mouthDisabled || a.talkBones.every(b=>b.worldScaleX<1e-8 && b.worldScaleY<1e-8);
          const tile=(turn-1)*2+(speaking?0:1), x=(tile%6)*249, y=Math.floor(tile/6)*530;
          ctx.drawImage(canvas,x,y);ctx.fillStyle='#ffffff';ctx.font='12px sans-serif';ctx.fillText(`${expressionState} / ${speaking?'talk':'closed'}`,x+4,y+524);
          rows.push({gameId:c.gameId,expressionState,speaking,closed,tracks:inspect.tracks[0],memory:inspect.memory,
            ok:speaking ? (a.mouthDisabled || (!closed && inspect.tracks[0][2]?.animation?.startsWith('xj_runtime_talk_'))) : closed});
        }
      }
      sheets.push({name:`${c.gameId}-18-draft-talk-closed.png`,href:sheet.toDataURL('image/png')});
    } finally {renderer?.dispose();canvas.remove();}
    await new Promise(resolve=>setTimeout(resolve,0));
  }
  const result={approval:false,source:'raw development draft; not A candidate artwork',rows,passed:rows.filter(r=>r.ok).length,failed:rows.filter(r=>!r.ok).length};
  results.textContent=JSON.stringify(result,null,2);
  for(const {name,href} of sheets) { const a=document.createElement('a');a.download=name;a.href=href;a.textContent=name;results.after(a,document.createElement('br')); }
  return result;
}
