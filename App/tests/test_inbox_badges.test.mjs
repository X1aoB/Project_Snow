import test from "node:test";
import assert from "node:assert/strict";
import { CloudSync, mark } from "../public_frontend/ui/cloud-sync.js";
import { GroupStore } from "../public_frontend/modules/group-store.mjs";
import { chatSnapshot, completeRounds, newGroup } from "../public_frontend/modules/group-protocol.mjs";
import { unreadMessages } from "../public_frontend/modules/group-history.mjs";

const members = ["000000000001", "000000000002"];
const group = newGroup(members, id => id, "合成测试群");

async function device() {
  const store = new GroupStore({ indexedDB: null, isWriter: () => true });
  await store.ready;
  await store.claimWriter();
  await store.create(group);
  return store;
}

async function round(store) {
  const { groups: [current], messages, records } = await store.state();
  const request = await store.begin(chatSnapshot(current, completeRounds(messages, records), {
    provider: "fixture", model: "fixture", credential: "fixture", local_day_key: "2026-12-18",
  }, { blocks: [{ type: "message", text: "合成输入" }] }));
  await store.commit(request, [{ utterance_index: 0, character_id: members[1],
    content_blocks: [{ type: "message", text: "甲" }, { type: "sticker", asset_id: "example_1" }] }],
  { terminal: { disposition: "complete", usage: {} } });
  return store.state();
}

test("a collision preserves only the out-of-order arrival across drafts and another round", async t => {
  const here = await device(), other = await device(), id = group.groupId;
  t.after(() => { here.close(); other.close(); });
  const remote = await round(other);
  const incoming = new Set(remote.messages.map(m => m.id));
  const reply = remote.messages.find(m => m.role === "character");
  assert.equal(reply.bubbles, 2);
  assert.equal(remote.messages[0].bubbles, undefined);
  await new Promise(resolve => setTimeout(resolve, 10));
  const local = await round(here);
  await here.markRead(id, 2);
  await here.saveDraft(id, "text", { text: "合成草稿" });
  const merge = () => here.applyCloud(id, { messages: remote.messages, records: remote.records, incoming });
  assert.deepEqual((await merge()).arrivals.map(m => m.id), [reply.id]);
  assert.deepEqual((await merge()).arrivals, []);
  const check = async () => {
    const { groups: [row], messages } = await here.state();
    assert.deepEqual(row.drafts.unreadCarry, [reply.id]);
    assert.equal(unreadMessages(row, messages).some(m => m.id === local.messages.at(-1).id), false);
    assert.ok(unreadMessages(row, messages).some(m => m.id === reply.id));
    assert.ok(!JSON.stringify(await here.exportBackup()).includes("unreadCarry"));
    return row;
  };
  assert.equal((await check()).drafts.text.text, "合成草稿");
  await here.saveDraft(id, "text", {});
  await check();
  await round(here);
  await check();
  await here.markRead(id, 6);
  const read = await here.state();
  assert.deepEqual(unreadMessages(read.groups[0], read.messages), []);
  assert.equal(read.groups[0].drafts.unreadCarry, undefined);
  await here.updateLocal(id, g => { g.drafts.unreadCarry = ["absent"]; });
  await merge();
  assert.equal((await here.state()).groups[0].drafts.unreadCarry, undefined);
});

test("the same imported round cannot turn into a fresh arrival on a later merge", async t => {
  const here = await device(), other = await device();
  t.after(() => { here.close(); other.close(); });
  const remote = await round(other);
  await here.restoreBackup(await other.exportBackup());
  assert.ok((await here.state()).messages.find(m => m.role === "character").imported);
  assert.ok(!JSON.stringify((await here.exportBackup()).messages).includes('"imported"'));
  const result = await here.applyCloud(group.groupId, { ...remote, incoming: new Set(remote.messages.map(m => m.id)) });
  const state = await here.state();
  assert.deepEqual(result.arrivals, []);
  assert.deepEqual(unreadMessages(state.groups[0], state.messages), []);
});

test("an old normalizer dropping optional counts acknowledges its own hash without echoing the row", async () => {
  const entries = new Map(), book = { meta: { at: 12 }, entries: () => entries, streams: () => ["thread:a"],
    note: (_, rows) => { for (const [id, row] of rows) entries.set(id, row); } };
  const seen = [], records = [];
  const local = { joins: () => false, scan: () => [{ stream: "thread:a", records }],
    apply: (_, rows) => new Map(rows.map(row => {
      seen.push(row.since);
      const { bubbles, ...data } = row.data;
      records.splice(0, records.length, { id: row.id, data, at: 10 });
      return [row.id, { data }];
    })) };
  const sync = new CloudSync({ local, book, now: () => 20 });
  const record = { id: "m:reply", data: { id: "reply", bubbles: 3 }, v: 14 };
  await sync.merge("thread:a", [record], false);
  await sync.observe(false);
  assert.deepEqual(entries.get(record.id), { v: 14, s: 1, h: mark({ id: "reply" }) });
  await sync.merge("thread:a", [record], false);
  await sync.observe(false);
  assert.equal(entries.get(record.id).s, 1);
  assert.deepEqual(seen, [12, 0]);
  book.meta.backfill = true;
  await sync.merge("thread:a", [{ ...record, id: "m:restored" }], false);
  assert.equal(seen.at(-1), 0);
});
