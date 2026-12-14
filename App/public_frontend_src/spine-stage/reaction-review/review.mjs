import {createApprovedSource} from '/modules/character-stage/approved-source.mjs';
import {sha256, verifiedBytes} from '/modules/character-stage/resources.mjs';
import {createWebGLRenderer} from '/modules/character-stage/webgl.mjs';
import spine from '/spine-stage/spine-webgl-3.8.95.mjs';
import {combinationKey, DEFAULT_EXPRESSIONS, queue, reviewStore} from './decisions.mjs';

const $ = id => document.getElementById(id);
const main = document.querySelector('main');
const labels = {
  neutral: '中性', happy: '开心', embarrassed: '害羞', angry: '生气', gentle_smile: '温柔微笑',
  amused: '忍俊不禁', teasing: '调侃', relieved: '释然', serious: '严肃', focused: '专注',
  thinking: '思考', confused: '困惑', skeptical: '怀疑', concerned: '担心', surprised: '惊讶',
  sad: '难过', disappointed: '失望', annoyed: '不满', lean_in: '靠近', tremble: '颤抖',
  recoil: '后退', startle: '惊跳', standard: '标准', soft: '柔和',
  draft: '待审', approved: '已通过', needs_revision: '要改'
};
const source = createApprovedSource();
const fps = 30;
const lastFrame = Number($('seek').max);
let index, legacy, store, packageSha256, items = [], frame = 0, raf = null;
let owner = 0, actorSession = null, tour = 0, lastBatch = [];
const selection = () => ({
  characterId: $('actor').value, expressionState: $('expression').value, stageMotion: $('motion').value
});
const pause = () => { cancelAnimationFrame(raf); raf = null; };
const beat = () => new Promise(resolve => setTimeout(resolve, 450));
function endTour() {
  tour++;
  $('tour').textContent = '正常速度连播 4 种反应';
  $('tour').setAttribute('aria-pressed', 'false');
  $('playing').textContent = '';
}

function options(select, entries) {
  select.replaceChildren(...entries.map(([key, label]) => new Option(label || key, key)));
}
function releaseActor() {
  if (!actorSession) return;
  actorSession.controller.abort();
  for (const renderer of actorSession.renderers) renderer.dispose();
  actorSession = null;
}
function loading() {
  pause();
  main.dataset.ready = 'false';
  $('timeline').disabled = $('verdict').disabled = true;
}
function fail(message) {
  endTour();
  loading();
  main.dataset.stage = 'empty';
  $('status').textContent = message;
  $('retry').hidden = false;
}
async function mountActor(characterId) {
  if (actorSession?.id === characterId) return actorSession.promise;
  releaseActor();
  main.dataset.stage = 'empty';
  const controller = new AbortController();
  const session = {id: characterId, controller, renderers: []};
  actorSession = session;
  const {signal} = controller;
  session.promise = (async () => {
    const [asset, bytes] = await Promise.all([
      source.loadAssets(characterId, 1024, signal),
      verifiedBytes(new URL('/candidate/', location.origin).href, index.characters[characterId], signal)
    ]);
    const actor = JSON.parse(new TextDecoder().decode(bytes));
    const old = legacy[characterId]?.motions;
    if (!old || index.motions.some(name => !old[name])) throw Error('旧骨骼包缺少此角色的动作');
    const views = [{}, {reviewMotions: old}, {reviewReaction: {...index, characters: {[characterId]: actor}}}];
    const canvases = document.querySelectorAll('canvas');
    for (const [i, view] of views.entries()) {
      signal.throwIfAborted();
      const canvas = canvases[i].cloneNode();
      canvases[i].replaceWith(canvas);
      const renderer = await createWebGLRenderer({canvas, spine, assets: [asset], signal, reviewClock: true,
        onLost: () => {
          if (session !== actorSession) return;
          owner++;
          releaseActor();
          fail('图形上下文中断。请重新载入这一项。');
        }, ...view});
      if (signal.aborted) { renderer.dispose(); signal.throwIfAborted(); }
      session.renderers.push(renderer);
    }
    return session.renderers;
  })();
  return session.promise;
}
function paint(next) {
  frame = Math.min(lastFrame, Math.max(0, next));
  const t = frame / fps;
  const value = {...selection(), reactionVariant: $('variant').value, eventKey: 'review', live: true, speaking: $('speaking').checked};
  const snapshot = {characters: [value], paused: false, reviewTime: t, reviewPoseTime: .85 + t};
  for (const renderer of actorSession.renderers) renderer.draw(0, snapshot, devicePixelRatio);
  $('seek').value = frame;
  $('clock').value = t.toFixed(2) + ' 秒 · 第 ' + frame + ' 帧';
}
function seek(next) {
  pause();
  try { paint(next); }
  catch { owner++; releaseActor(); fail('绘制未完成。请重新载入这一项。'); }
}
function play(ended = () => {}) {
  pause();
  const initial = frame === lastFrame ? 0 : frame;
  const start = performance.now();
  function tick(now) {
    const next = Math.min(lastFrame, initial + Math.floor((now - start) * fps / 1000));
    try { if (next !== frame) paint(next); }
    catch { owner++; releaseActor(); fail('播放中断。请重新载入这一项。'); return; }
    raf = next === lastFrame ? null : requestAnimationFrame(tick);
    if (!raf) ended();
  }
  raf = requestAnimationFrame(tick);
}
// The reaction face is only held for about a third of a second, so it has to be judged at full speed.
async function startTour() {
  endTour();
  const ticket = tour, here = selection();
  const same = item => item.characterId === here.characterId && item.expressionState === here.expressionState;
  $('tour').textContent = '停止连播';
  $('tour').setAttribute('aria-pressed', 'true');
  for (let at = items.findIndex(same); at >= 0 && at < items.length; at++) {
    if (!$('onward').checked && !same(items[at])) break;
    if (!await choose(items[at]) || ticket !== tour) return;
    $('playing').textContent = [index.characters[items[at].characterId].name, labels[items[at].expressionState],
      labels[items[at].stageMotion]].join(' · ');
    await beat();
    if (ticket !== tour) return;
    await new Promise(resolve => play(resolve));
    if (ticket !== tour) return;
    await beat();
    if (ticket !== tour) return;
  }
  endTour();
}
function refreshDecision() {
  const row = store.get(selection(), $('variant').value);
  $('note').value = row.note;
  $('decision').textContent = labels[row.decision];
  $('approve').setAttribute('aria-pressed', String(row.decision === 'approved'));
  $('revise').setAttribute('aria-pressed', String(row.decision === 'needs_revision'));
  $('clear').disabled = row.decision === 'draft';
}
function position() {
  const key = combinationKey(selection());
  return items.findIndex(item => combinationKey(item) === key);
}
function refreshProgress() {
  const pos = position();
  const done = items.filter(store.reviewed).length;
  $('progress').textContent = '第 ' + (pos + 1) + ' / ' + items.length + ' 项 · 已审 ' + done + ' 项';
  $('previous').disabled = pos <= 0;
  $('next').disabled = pos >= items.length - 1;
  $('unseen').disabled = done === items.length;
  for (const [id, label, list] of batches()) {
    const left = list.filter(item => !store.reviewed(item)).length;
    $(id).textContent = label + '（' + left + ' 项）';
    $(id).disabled = !left;
  }
}
function batches() {
  const {characterId, stageMotion} = selection();
  const mine = items.filter(item => item.characterId === characterId);
  return [
    ['approve-motion', '通过这位的「' + labels[stageMotion] + '」', mine.filter(item => item.stageMotion === stageMotion)],
    ['approve-actor', '通过这位的其余全部', mine],
    ['approve-rest', '通过所有角色的其余全部', items]
  ];
}
function saveBatch(change) {
  try { change(); }
  catch { $('decision').textContent = '没有全部保存。请检查浏览器本机存储后重试。'; }
  refreshDecision(); refreshProgress();
  $('undo').hidden = !lastBatch.length;
}
function refreshVariants(preferred) {
  const {stageMotion, expressionState} = selection();
  const variants = index.rules[stageMotion][expressionState];
  options($('variant'), Object.entries(variants).map(([key, donor]) =>
    [key, (labels[key] || key) + ' · ' + (donor ? labels[donor] : '保留原表情')]));
  if (Object.hasOwn(variants, preferred)) $('variant').value = preferred;
}
async function prepare(reset = true) {
  const revision = ++owner;
  loading();
  $('retry').hidden = true;
  $('status').textContent = '正在准备三栏立绘…';
  refreshDecision(); refreshProgress();
  const {characterId, expressionState, stageMotion} = selection();
  const reactionVariant = $('variant').value;
  try {
    const renderers = await mountActor(characterId);
    if (revision !== owner) return;
    await Promise.all(renderers.map(renderer => renderer.prepareReview(characterId, expressionState, {stageMotion, reactionVariant})));
    if (revision !== owner) return;
    paint(reset ? 0 : frame);
    $('timeline').disabled = $('verdict').disabled = $('tour').disabled = false;
    main.dataset.ready = 'true';
    main.dataset.stage = 'shown';
    $('status').textContent = '三栏已同步，30 帧/秒。';
    return true;
  } catch (error) {
    if (revision !== owner) return;
    releaseActor();
    fail('立绘载入失败，请核对素材或重新载入。' + (error?.message || ''));
  }
}
function choose(item) {
  if (!item) return false;
  $('actor').value = item.characterId;
  $('expression').value = item.expressionState;
  $('motion').value = item.stageMotion;
  refreshVariants('standard');
  return prepare();
}
function save(decision, editing = false) {
  try {
    store.save(selection(), $('variant').value, decision, $('note').value);
    if (!editing) refreshDecision();
    refreshProgress();
  } catch { $('decision').textContent = '保存失败。请检查浏览器本机存储后重试。'; }
}
async function init() {
  if (!['127.0.0.1', 'localhost'].includes(location.hostname)) throw Error('仅供本机审阅');
  async function request(path) {
    const response = await fetch(path, {credentials: 'omit', cache: 'no-store', redirect: 'error'});
    if (!response.ok) throw Error('缺少 ' + path);
    return response;
  }
  const [bytes, identity, old] = await Promise.all([
    request('/candidate/index.json').then(r => r.arrayBuffer()),
    request('/review-package.json').then(r => r.json()),
    request('/legacy/motions.json').then(r => r.json())
  ]);
  packageSha256 = await sha256(bytes);
  if (identity.packageSha256 !== packageSha256) throw Error('候选清单摘要不一致');
  index = JSON.parse(new TextDecoder().decode(bytes));
  if (index.schema !== 'snow.spine.reactions/1' || index.candidate !== 'mo.01') throw Error('候选版本不匹配');
  legacy = old;
  store = reviewStore(localStorage, index, packageSha256);
  $('hash').textContent = packageSha256;
  options($('actor'), Object.entries(index.characters).map(([id, entry]) => [id, entry.name]));
  options($('motion'), index.motions.map(key => [key, labels[key]]));
  options($('expression'), index.expressions.map(key => [key, labels[key]]));
  items = queue(index);
  $('filters').disabled = $('scope').disabled = $('export').disabled = false;
  choose(items[0]);
}

for (const id of ['actor', 'expression', 'motion']) $(id).onchange = () => {
  endTour();
  if (!DEFAULT_EXPRESSIONS.includes($('expression').value)) $('scope').value = 'all';
  items = queue(index, $('scope').value === 'all');
  refreshVariants('standard');
  void prepare();
};
$('scope').onchange = () => {
  endTour();
  items = queue(index, $('scope').value === 'all');
  if (position() < 0) choose({...selection(), expressionState: DEFAULT_EXPRESSIONS[0]});
  else refreshProgress();
};
$('variant').onchange = () => { endTour(); void prepare(false); };
$('next').onclick = () => { endTour(); void choose(items[position() + 1]); };
$('previous').onclick = () => { endTour(); void choose(items[position() - 1]); };
$('unseen').onclick = () => {
  endTour();
  const start = position() + 1;
  void choose([...items.slice(start), ...items.slice(0, start)].find(item => !store.reviewed(item)));
};
$('tour').onclick = () => {
  if ($('tour').getAttribute('aria-pressed') === 'true') { endTour(); pause(); }
  else void startTour();
};
for (const [position, id] of ['approve-motion', 'approve-actor', 'approve-rest'].entries()) {
  $(id).onclick = () => saveBatch(() => {
    lastBatch = store.undecided(batches()[position][2]); // known first, so a partial save can be taken back
    store.approveBatch(lastBatch);
  });
}
$('undo').onclick = () => saveBatch(() => { store.undo(lastBatch); lastBatch = []; });
addEventListener('keydown', event => {
  if (event.ctrlKey || event.metaKey || event.altKey || event.target.closest('input, select, textarea, summary')) return;
  const id = {ArrowLeft: 'previous', ArrowRight: 'next', 1: 'approve', 2: 'revise'}[event.key]
    || (event.key === ' ' && !event.target.closest('button') && (raf ? 'pause' : 'play'));
  if (!id || $(id).matches(':disabled')) return;
  event.preventDefault();
  $(id).click();
});
$('retry').onclick = () => store ? void prepare(false) : location.reload();
$('play').onclick = () => { endTour(); play(); };
$('pause').onclick = () => { endTour(); pause(); };
$('back').onclick = () => { endTour(); seek(frame - 1); };
$('forward').onclick = () => { endTour(); seek(frame + 1); };
$('seek').oninput = () => { endTour(); seek(Number($('seek').value)); };
$('speaking').onchange = () => { if (!raf) seek(frame); };
$('approve').onclick = () => save('approved');
$('revise').onclick = () => { endTour(); pause(); save('needs_revision'); $('note').focus(); };
$('clear').onclick = () => save('draft');
$('note').oninput = () => save(store.get(selection(), $('variant').value).decision, true);
$('export').onclick = () => {
  const receipt = store.receipt();
  const url = URL.createObjectURL(new Blob([JSON.stringify(receipt, null, 2) + '\n'], {type: 'application/json'}));
  const link = document.createElement('a');
  link.href = url;
  link.download = 'mo.01-审阅回执-' + packageSha256.slice(0, 12) + '.json';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};
addEventListener('storage', event => {
  if (!store || event.storageArea !== localStorage) return;
  if (event.key === null) { location.reload(); return; }
  store.refresh(event.key); refreshDecision(); refreshProgress();
});
new ResizeObserver(() => { if (main.dataset.ready === 'true') paint(frame); }).observe(document.querySelector('.stages'));
addEventListener('pagehide', () => { owner++; pause(); releaseActor(); source.dispose(); }, {once: true});
init().catch(error => fail('审阅页未能载入。' + error.message));
