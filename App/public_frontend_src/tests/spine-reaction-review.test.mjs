import test from 'node:test';
import assert from 'node:assert/strict';
import {queue, DEFAULT_EXPRESSIONS, combinationKey, reviewStore} from '../spine-stage/reaction-review/decisions.mjs';

function fixture() {
  const expressions = [...DEFAULT_EXPRESSIONS, 'surprised', ...Array.from({length: 13}, (_, i) => 'other' + i)];
  const motions = ['lean_in', 'recoil', 'tremble', 'startle'];
  const rules = Object.fromEntries(motions.map(motion => [motion,
    Object.fromEntries(expressions.map(expression =>
      [expression, {standard: expression === 'surprised' ? null : 'surprised', soft: 'focused'}]))]));
  const characters = Object.fromEntries(Array.from({length: 22}, (_, i) => ['person' + i, {sha256: String(i).padStart(64, '0')}]));
  return {candidate: 'mo.01', expressions, motions, rules, characters};
}
function memory() {
  const data = new Map();
  return {
    get length() { return data.size; },
    key: i => [...data.keys()][i],
    getItem: key => data.get(key) ?? null,
    setItem: (key, value) => data.set(key, value)
  };
}

test('review queue covers each of the four default expressions and every optional combination once', () => {
  const index = fixture();
  const base = queue(index), all = queue(index, true);
  assert.equal(new Set(base.map(combinationKey)).size, 352);
  assert.equal(new Set(all.map(combinationKey)).size, 1584);
  assert.deepEqual(new Set(base.map(item => item.expressionState)), new Set(DEFAULT_EXPRESSIONS));
  assert.equal(all.filter(row => row.expressionState === 'surprised').length, 88);
});

test('replacing an approved variant keeps its notes and exports one choice with the correct identities', () => {
  const index = fixture(), data = memory(), [item, neighbour] = queue(index);
  const store = reviewStore(data, index, 'b'.repeat(64), () => '2026-12-05');
  assert.deepEqual(store.receipt().decisions, []);
  store.save(item, 'standard', 'approved', '第一版的眉毛');
  store.save(item, 'soft', 'approved', '选这个');
  store.save(neighbour, 'standard', 'needs_revision', '第六帧');
  const receipt = reviewStore(data, index, 'b'.repeat(64)).receipt();
  assert.equal(receipt.packageSha256, 'b'.repeat(64));
  assert.equal(receipt.defaultReviewed, 2);
  assert.equal(receipt.defaultTotal, 352);
  const [old, selected, rejection] = receipt.decisions;
  assert.deepEqual([old.variant, old.decision, old.note], ['standard', 'draft', '第一版的眉毛']);
  assert.deepEqual([selected.variant, selected.decision, selected.note], ['soft', 'approved', '选这个']);
  assert.deepEqual([selected.donorExpression, selected.characterSha256], ['focused', index.characters[item.characterId].sha256]);
  assert.deepEqual([rejection.stageMotion, rejection.note], [neighbour.stageMotion, '第六帧']);
  assert.equal(reviewStore(data, index, 'c'.repeat(64)).receipt().defaultReviewed, 0);
  store.save(item, 'soft', 'draft', '');
  assert.equal(store.reviewed(item), false);
  assert.equal(store.receipt().defaultReviewed, 1);
});

test('a batch approves only undecided rows, is marked in the receipt and can be taken back', () => {
  const index = fixture(), data = memory(), store = reviewStore(data, index, 'b'.repeat(64), () => '2026-12-07');
  const [revise, soft, noted, ...rest] = queue(index).filter(item => item.characterId === 'person0');
  store.save(revise, 'standard', 'needs_revision', '第六帧');
  store.save(soft, 'soft', 'approved', '');
  store.save(noted, 'standard', 'draft', '再看一眼');
  const batch = store.undecided(queue(index).filter(item => item.characterId === 'person0'));
  assert.equal(batch.length, 14);
  store.approveBatch(batch);
  const reopened = reviewStore(data, index, 'b'.repeat(64)), receipt = reopened.receipt();
  assert.deepEqual([receipt.defaultReviewed, receipt.approvedInBatches, receipt.decisions.length], [16, 14, 16]);
  assert.equal(receipt.decisions.find(row => row.note === '第六帧').decision, 'needs_revision');
  assert.equal(receipt.decisions.filter(row => row.decision === 'approved' && !row.batch).length, 1);
  assert.equal(reopened.get(noted, 'standard').note, '再看一眼');
  store.save(rest[0], 'standard', 'needs_revision', '后来发现');
  store.save(rest[1], 'standard', 'approved', '单独看过');
  store.undo(batch);
  assert.deepEqual([store.receipt().defaultReviewed, store.receipt().approvedInBatches], [4, 0]);
  assert.equal(store.get(rest[1], 'standard').decision, 'approved');
  assert.equal(store.get(noted, 'standard').note, '再看一眼');
});

test('a note on an optional combination persists without granting approval and keep-face exports null', () => {
  const index = fixture(), data = memory();
  const item = queue(index, true).find(row => row.expressionState === 'surprised');
  const first = reviewStore(data, index, 'a'.repeat(64));
  const second = reviewStore(data, index, 'a'.repeat(64));
  first.save(item, 'standard', 'draft', '回看嘴型');
  second.refresh(data.key(0));
  assert.equal(second.get(item, 'standard').note, '回看嘴型');
  assert.equal(second.reviewed(item), false);
  second.save(item, 'standard', 'approved', '回看嘴型');
  first.refresh(data.key(0));
  const receipt = first.receipt();
  assert.equal(receipt.decisions[0].donorExpression, null);
  assert.equal(receipt.defaultReviewed, 0);
  assert.equal(receipt.decisions[0].decision, 'approved');
  assert.throws(() => first.save(item, 'nonexistent', 'approved', ''));
});
