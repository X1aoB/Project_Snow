import config from './preview-config.mjs';
import { verifiedBytes, createAssetSource, dataImage } from './modules/resources.mjs';
import { createCharacterStage } from './modules/character-stage.mjs';
import { EXPRESSIONS } from './modules/model.mjs';

if (!['localhost', '127.0.0.1'].includes(location.hostname)) throw Error('Local preview only');
const root = new URL('./', location.href).href;
const violations = [], errors = [];
document.addEventListener('securitypolicyviolation', e => violations.push({ directive: e.effectiveDirective, blocked: e.blockedURI, file: e.sourceFile, line: e.lineNumber }));
window.addEventListener('error', () => errors.push('window_error'));
window.addEventListener('unhandledrejection', () => errors.push('unhandled_rejection'));
const manifest = JSON.parse(new TextDecoder().decode(await verifiedBytes(root, config)));
if (manifest.schema !== 'project-snow-spine-preview-1' || !manifest.developmentOnly || manifest.publicUseAuthorized || manifest.humanApproval) throw Error('Preview gate');
const characters = manifest.characters, source = createAssetSource({ root, characters, allowDraft: true });
const host = document.getElementById('host'), select = document.getElementById('character'), layout = document.getElementById('layout');
for (const c of characters) { const o = document.createElement('option'); o.value = c.characterId; o.textContent = `${c.gameId} ${c.label}`; select.append(o); }
let stage, epoch = 0, lastRenderer, clicks = 0;
let currentUtterance, turn = 0, speakerIndex = 0;
const expression = document.getElementById('expression');
for (const state of EXPRESSIONS) { const option = document.createElement('option'); option.value = option.textContent = state; expression.append(option); }
document.getElementById('speak').addEventListener('click', async () => {
  const at = characters.findIndex(c => c.characterId === select.value);
  const characterId = characters[(at + speakerIndex) % characters.length].characterId;
  currentUtterance = { sceneKey:'preview',epoch,requestId:'synthetic-preview',utteranceIndex:++turn,characterId,
    expressionState:expression.value,stageMotion:document.getElementById('motion').value,live:true };
  await stage.presentUtterance(currentUtterance); stage.setSpeaking({...currentUtterance,speaking:true});
});
document.getElementById('close-mouth').addEventListener('click', () => { if(currentUtterance) stage.setSpeaking({...currentUtterance,speaking:false}); });
document.getElementById('next-speaker').addEventListener('click', () => { speakerIndex = (speakerIndex + 1) % 5; document.getElementById('speak').click(); });
document.getElementById('inspect').addEventListener('click', () => { document.getElementById('results').textContent = JSON.stringify(window.W2.inspect(),null,2); });
document.getElementById('expressions-test').addEventListener('click', async () => {
  stage?.dispose();
  try { const {reviewExpressions}=await import('./expression-review.mjs'); await reviewExpressions({characters,source,host,results:document.getElementById('results')}); }
  catch(e) { document.getElementById('results').textContent=String(e.stack); }
});
document.getElementById('acceptance').addEventListener('click',async()=>{
  stage?.dispose();
  try { const {acceptance}=await import('./stage-acceptance.mjs');await acceptance({root,characters,source,host,results:document.getElementById('results')}); }
  catch(e){document.getElementById('results').textContent=String(e.stack);}
});
async function dynamic(options) {
  const { createWebGLRenderer } = await import('./modules/webgl.mjs');
  try { lastRenderer = await createWebGLRenderer(options); return lastRenderer; }
  catch (e) { if (e.name !== 'AbortError') document.getElementById('results').textContent = String(e.message); throw e; }
}
function mountStatic({ host: cell, characterId }) {
  const controller = new AbortController(), character = characters.find(c => c.characterId === characterId);
  const label = document.createElement('span'); label.textContent = character.label; cell.append(label);
  void verifiedBytes(root, character.neutral, controller.signal).then(bytes => dataImage(bytes, 'image/webp', controller.signal)).then(img => {
    if (!controller.signal.aborted) { img.alt = character.label; cell.replaceChildren(img); }
  }).catch(() => {});
  return { update() {}, dispose() { controller.abort(); cell.replaceChildren(); } };
}
function start() {
  stage?.dispose(); lastRenderer = null;
  const mobile = layout.value === 'mobile', gathering = ['gathering', 'mobile'].includes(layout.value);
  host.classList.toggle('mobile', mobile);
  const at = characters.findIndex(c => c.characterId === select.value);
  speakerIndex = 0;
  const ids = Array.from({ length: gathering ? 5 : 1 }, (_, i) => characters[(at + i) % characters.length].characterId);
  stage = createCharacterStage({ host, mode: gathering ? 'gathering' : 'single', characterIds: characters.map(c => c.characterId),
    channel: 'in_person', dynamicEnabled: layout.value !== 'static', mobile, mountStatic, loadAssets: source.load, createDynamic: dynamic,
    onStatus: status => { document.getElementById('status').textContent = JSON.stringify(status); } });
  stage.setParticipants({ sceneKey: 'preview', epoch: ++epoch, characterIds: ids });
}
select.addEventListener('change', start); layout.addEventListener('change', start);
document.getElementById('restart').addEventListener('click', start);
document.getElementById('pause').addEventListener('click', () => stage.pause());
document.getElementById('resume').addEventListener('click', () => stage.resume());
document.getElementById('touch-target').addEventListener('click', e => { e.target.textContent = `点击核验：${++clicks}`; });
window.addEventListener('pagehide', () => { stage?.dispose(); source.dispose(); });
if (new URLSearchParams(location.search).get('selftest') !== '1') start();

// Explicit review API only in the ignored, loopback-only preview package. No chat identifiers.
window.W2 = {
  ready: true,
  inspect: () => ({ renderer: lastRenderer?.inspect(), canvasCount: host.querySelectorAll('canvas').length,
    canvas: [...host.querySelectorAll('canvas')].map(c => ({ width: c.width, height: c.height, cssWidth: c.clientWidth, cssHeight: c.clientHeight, pointerEvents: getComputedStyle(c).pointerEvents })),
    violations: [...violations], errors: [...errors] }),
  async smoke() {
    stage?.dispose(); host.replaceChildren();
    const { createWebGLRenderer, loadSpine } = await import('./modules/webgl.mjs');
    const spine = await loadSpine(), rows = [], screenshots = [];
    for (const tier of [2048, 1024]) for (const c of characters) {
      const canvas = document.createElement('canvas'); canvas.style.cssText = 'width:498px;height:1024px;pointer-events:none'; host.append(canvas);
      const signal = new AbortController().signal; let renderer;
      const t0 = performance.now();
      try {
        const asset = await source.load(c.characterId, tier, signal);
        renderer = await createWebGLRenderer({ canvas, assets: [asset], signal, spine, onLost() {} });
        renderer.draw(0.8, { characters: [] }, 1);
        const gl = canvas.getContext('webgl'), pixels = new Uint8Array(canvas.width * canvas.height * 4);
        gl.readPixels(0, 0, canvas.width, canvas.height, gl.RGBA, gl.UNSIGNED_BYTE, pixels);
        let visible = 0, overAlpha = 0, maxY = -1;
        for (let i = 0; i < pixels.length; i += 4) { if (pixels[i + 3]) { visible++; maxY=Math.max(maxY,Math.floor(i/4/canvas.width)); } if (Math.max(pixels[i], pixels[i + 1], pixels[i + 2]) > pixels[i + 3] + 2) overAlpha++; }
        const topMargin=canvas.height-1-maxY;
        screenshots.push({ name: `${c.gameId}-${tier}-t0800.png`, data: canvas.toDataURL('image/png').split(',')[1] });
        const next = c.animations.find(a => /_stand_/.test(a));
        let phaseError = 0, otherTrackPreserved = true;
        if (next) {
          renderer.setTrackAnimation(c.characterId, 1, asset.animation);
          renderer.setTrackAnimation(c.characterId, 0, next);
          const inspect = renderer.inspect();
          phaseError = Math.abs(inspect.tracks[0][0].time - 0.8);
          otherTrackPreserved = inspect.tracks[0][1]?.animation === asset.animation;
          renderer.draw(1 / 60, {}, 1);
        }
        rows.push({ gameId: c.gameId, tier, visible, overAlpha, topMargin, phaseError, otherTrackPreserved, ...renderer.inspect(), milliseconds: Math.round(performance.now() - t0),
          ok: visible > 1000 && topMargin > 2 && overAlpha === 0 && phaseError < 1e-8 && otherTrackPreserved });
      } catch (error) { rows.push({ gameId: c.gameId, tier, ok: false, error: String(error.message) }); }
      finally { renderer?.dispose(); canvas.remove(); }
    }
    // Context churn is sequential and explicit. Renderer.dispose calls loseContext each time.
    let churn = 0;
    for (let i = 0; i < 20; i++) {
      const canvas = document.createElement('canvas'); host.append(canvas); let renderer;
      try { renderer = await createWebGLRenderer({ canvas, assets: [await source.load(characters[0].characterId, 1024)], signal: new AbortController().signal, spine, onLost() {} }); renderer.draw(0, {}, 1); churn++; }
      finally { renderer?.dispose(); canvas.remove(); }
    }
    const result = { rows, passed: rows.filter(r => r.ok).length, failed: rows.filter(r => !r.ok).length, churn, violations: [...violations], errors: [...errors], dpr: devicePixelRatio,
      note: 'Synthetic tests are separate. Real-source loading/pixels only; not artwork approval, W3/W4 or device performance acceptance.' };
    document.getElementById('results').textContent = JSON.stringify(result, null, 2);
    window.W2.screenshots = screenshots; window.W2.result = result;
    const download = document.createElement('a'); download.textContent = '保存自检 JSON'; download.download = 'w2-browser-results.json';
    download.href = 'data:application/json;charset=utf-8,' + encodeURIComponent(JSON.stringify(result, null, 2));
    document.getElementById('results').after(download);
    const images = document.createElement('details'), summary = document.createElement('summary'); summary.textContent = '44 张固定 0.8 秒截图（本机）'; images.append(summary);
    for (const shot of screenshots) { const link = document.createElement('a'); link.textContent = shot.name; link.download = shot.name; link.href = 'data:image/png;base64,' + shot.data; images.append(link, document.createElement('br')); }
    download.after(images);
    start(); return result;
  },
};
document.getElementById('smoke').addEventListener('click', async e => {
  e.target.disabled = true; document.getElementById('results').textContent = '正在执行本机自检…';
  try { await window.W2.smoke(); } catch (error) { document.getElementById('results').textContent = String(error.message); }
  finally { e.target.disabled = false; }
});
if (new URLSearchParams(location.search).get('selftest') === '1') {
  document.getElementById('results').textContent = '正在执行本机自检…';
  await window.W2.smoke();
}
