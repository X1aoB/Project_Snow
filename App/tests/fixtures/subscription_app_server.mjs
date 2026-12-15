// Offline App Server for the pipe test. Does not read any actual account files.
import { createInterface } from 'node:readline';
import assert from 'node:assert/strict';
if (process.argv.includes('--version')) {
  console.log('codex-cli 0.170.0');
  process.exit(0);
}
const config = {};
for (const [index, flag] of process.argv.entries()) {
  if (flag !== '-c') continue;
  const [key, ...raw] = process.argv[index + 1].split('=');
  const parts = key.split('.');
  const leaf = parts.pop();
  const container = parts.reduce((o, field) => (o[field] ??= {}), config);
  container[leaf] = JSON.parse(raw.join('='));
}
const model = 'gpt-6.3-astra', effort = 'persistent', threadId = 'synthetic';
const post = packet => console.log(JSON.stringify(packet));
let turns = 0;
for await (const line of createInterface({ input: process.stdin })) {
  const { method, id, params } = JSON.parse(line);
  if (id == null) continue;
  const send = result => post({ id, result });
  switch (method) {
    case 'initialize': send({}); break;
    case 'config/read': send({ config }); break;
    case 'account/read':
      assert.equal(params.refreshToken, false);
      send({ account: { type: 'chatgpt' } }); break;
    case 'model/list':
      send({ data: [{ id: model, model, displayName: 'Fixture', inputModalities: ['text'],
        supportedReasoningEfforts: [{ reasoningEffort: effort }], defaultReasoningEffort: effort }] });
      break;
    case 'thread/start':
      assert.equal(params.model, model);
      assert.equal(params.config.model_reasoning_effort, effort);
      assert.equal(params.ephemeral, true);
      send({ thread: { id: threadId, ephemeral: true }, model, reasoningEffort: effort,
        sandbox: { type: 'readOnly', networkAccess: false } });
      break;
    case 'mcpServerStatus/list': send({ data: [] }); break;
    case 'turn/start':
      assert.equal(params.effort, effort);
      assert.equal(++turns, 1);
      send({ turn: { id: 'only-turn' } });
      post({ method: 'item/completed', params: { threadId, item: { type: 'agentMessage', text: '合成答复' } } });
      post({ method: 'turn/completed', params: { threadId, turn: { status: 'completed' } } });
      break;
    case 'thread/unsubscribe': send({}); break;
    default: throw Error('unexpected RPC');
  }
}
