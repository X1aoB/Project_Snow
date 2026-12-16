import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';

const app = readFileSync(new URL('../../public_frontend/app.js', import.meta.url), 'utf8');
const source = app.slice(app.indexOf('let wardrobe = null;'), app.indexOf('async function loadConfig(config,'));
function fixture(config = { wardrobe: {} }) {
  const stageButton = { hidden: true };
  const jobs = [], notices = [], paints = [];
  const ctx = {
    state: { config }, accountSpace: {}, leavingSpace: false, localPreferences: {},
    homeRoot: { hidden: false }, $: () => stageButton,
    toast: m => notices.push(m), renderHomeSoon: () => paints.push(true),
    homeView: () => ({ ready: true }),
    loadOptionalModule: async () => ({ readWardrobe() {
      const job = Promise.withResolvers();
      jobs.push(job);
      return job.promise;
    } })
  };
  vm.createContext(ctx);
  vm.runInContext(source, ctx);
  return { ctx, jobs, notices, paints, stageButton, value: () => vm.runInContext('wardrobe', ctx) };
}
const tick = () => new Promise(resolve => setImmediate(resolve));

test('no configured wardrobe stays unavailable without a transfer', async () => {
  const f = fixture({});
  assert.equal(await f.ctx.retryWardrobe(), null);
  assert.equal(f.jobs.length, 0);
});
test('many clicks share one transfer, failed loads can be retried, a ready wardrobe is reused', async () => {
  const f = fixture();
  const first = f.ctx.retryWardrobe();
  const others = Array.from({ length: 8 }, () => f.ctx.retryWardrobe());
  await tick();
  assert.equal(f.jobs.length, 1);
  f.jobs[0].reject(Error('simulated unavailable descriptor'));
  assert.ok((await Promise.all([first, ...others])).every(x => x === null));
  assert.equal(f.notices.length, 1);
  assert.equal(f.stageButton.hidden, true);
  const second = f.ctx.retryWardrobe();
  await tick();
  const restored = { revision: 2 };
  f.jobs[1].resolve(restored);
  assert.ok((await second).ready);
  assert.ok((await f.ctx.retryWardrobe()).ready);
  assert.equal(f.jobs.length, 2);
  assert.equal(f.value(), restored);
  assert.equal(f.paints.length, 1);
  assert.equal(f.stageButton.hidden, false);
});
for (const [title, invalidate] of Object.entries({
  switched: ctx => { ctx.accountSpace = {}; },
  leaving: ctx => { ctx.leavingSpace = true; },
  changing: ctx => { ctx.state.changingAccount = true; },
  replaced: ctx => { ctx.state.config = { wardrobe: {} }; }
})) {
  test('a late result is dropped after identity or config changes · ' + title, async () => {
    const f = fixture();
    const value = f.ctx.retryWardrobe();
    await tick(); invalidate(f.ctx); f.jobs[0].resolve({});
    assert.equal(await value, null);
    assert.equal(f.value(), null);
    assert.equal(f.paints.length, 0);
    assert.equal(f.stageButton.hidden, true);
    assert.equal(f.notices.length, 0);
  });
}
test('a completed download never opens the sheet after navigating away', async () => {
  const f = fixture({ local_wardrobe: {} });
  const value = f.ctx.retryWardrobe();
  await tick(); f.ctx.homeRoot.hidden = true; f.jobs[0].resolve({});
  assert.equal(await value, null);
  assert.equal(f.notices.length, 0);
});
