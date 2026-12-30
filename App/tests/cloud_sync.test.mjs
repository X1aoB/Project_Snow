// Merging one visitor's devices. The server below keeps the rules of backend/snow_app/chat_sync/store.py.
import test from "node:test";
import assert from "node:assert/strict";
import { CloudSync, canonical, clearBody, mark } from "../public_frontend/ui/cloud-sync.js";

test("only confirmed thread clears carry the original inbox cutoff, even across a server rollback", () => {
  const timeline = "ab1234567890", r = { letter_clear_through: true, timeline };
  const cursor = timeline + ".6", stream = "thread:a", fixed = { through: 4, timeline };
  const meta = { letterClears: { [stream]: fixed } };
  const body = { stream_id: stream, expected_epoch: 1, cursor };
  assert.deepEqual(clearBody(stream,1,cursor,{},{}), body);
  assert.deepEqual(clearBody(stream,1,cursor,{},r), {...body,letter_through:0});
  assert.deepEqual(clearBody(stream,1,cursor,meta,r), {...body,letter_through:4});
  assert.deepEqual(clearBody(stream,1,cursor,meta,{}), {...body,letter_through:4});
  assert.deepEqual(clearBody(stream,1,"",meta,r), {...body,cursor:timeline+".0",letter_through:4});
  assert.throws(()=>clearBody(stream,1,"098765432100.9",meta,r), /record_space_changed/);
  assert.ok(!("letter_through" in clearBody("shared",1,cursor,meta,r)));
  assert.ok(!("letter_through" in clearBody("group:a",1,cursor,meta,r)));
  for (const through of [undefined, "5", -1, NaN, Number.MAX_SAFE_INTEGER+1]) {
    assert.equal(clearBody(stream,1,cursor,{letterClears:{[stream]:{through}}},r).letter_through,0);
  }
});

class Server {
  constructor() { this.timeline = 1; this.head = 0; this.blocks = []; this.streams = new Map(); this.time = 1000; this.lose = 0; }
  pull(cursor) {
    const [timeline, position] = String(cursor || "").split("."), known = Number(timeline) === this.timeline && Number(position) <= this.head, after = known ? Number(position) : 0;
    const clears = [...this.streams].filter(([, value]) => value.clearedSeq > after).map(([stream_id, value]) => ({ stream_id, epoch: value.epoch, cleared_ms: value.clearedMs }));
    const rows = this.blocks.filter(block => block.seq > after), page = rows.slice(0, 3), more = rows.length > page.length;
    return structuredClone({ reset: Boolean(cursor) && !known, more, clears, blocks: page.map(({ stream_id, records }) => ({ stream_id, records })), cursor: `${this.timeline}.${more ? page.at(-1).seq : this.head}` });
  }
  push(block) {
    assert.ok(block.records.length && block.records.every(record => record.v > 0 && Object.keys(record).length === 3));
    const stream = this.streams.get(block.stream_id) || { epoch: 0, clearedSeq: 0 }, same = this.blocks.find(item => item.block_id === block.block_id);
    if (same) return { seq: same.seq, duplicate: true };
    if (block.epoch !== stream.epoch) throw Error("stream_cleared");
    this.streams.set(block.stream_id, stream);
    this.blocks.push(structuredClone({ ...block, seq: ++this.head }));
    if (this.lose > 0) { this.lose -= 1; throw Error("network_unavailable"); }
    return { seq: this.head };
  }
  clear(stream, expected, cursor) {
    const old = this.streams.get(stream) || { epoch: 0 };
    const [timeline, position] = (cursor || "").split(".");
    if ((cursor && (Number(timeline) !== this.timeline || Number(position) > this.head)) || expected > old.epoch) throw Error("record_space_changed");
    if (expected < old.epoch) return { epoch: old.epoch };
    this.blocks = this.blocks.filter(block => block.stream_id !== stream);
    this.streams.set(stream, { epoch: old.epoch + 1, clearedSeq: ++this.head, clearedMs: this.time });
    return { epoch: old.epoch + 1 };
  }
  save() { return structuredClone({ head: this.head, blocks: this.blocks, streams: [...this.streams] }); }
  restore(copy) { Object.assign(this, { timeline: this.timeline + 1, head: copy.head, blocks: structuredClone(copy.blocks), streams: new Map(structuredClone(copy.streams)) }); }
}
class Book {
  constructor() { this.meta = { cursor: "", epochs: {}, clears: [] }; this.known = new Map(); }
  entries(stream) { if (!this.known.has(stream)) this.known.set(stream, new Map()); return this.known.get(stream); }
  streams() { return [...this.known.keys()]; }
  async note(stream, rows) { for (const [id, entry] of rows) this.entries(stream).set(id, entry); }
  async drop(stream, ids = [...this.entries(stream).keys()]) { for (const id of ids) this.entries(stream).delete(id); }
  async save() {}
}
/** Messages never change, a notebook is the union of both sides, settings follow the later change. */
class Device {
  constructor(server) {
    this.server = server; this.data = new Map(); this.book = new Book();
    this.sync = new CloudSync({ book: this.book, now: () => server.time, remote: { pull: async cursor => server.pull(cursor), push: async block => server.push(block), clear: async (...args) => server.clear(...args) }, local: {
      scan: async () => [...this.data].map(([stream, rows]) => ({ stream, records: [...rows].map(([id, value]) => ({ id, at: value.at || 1, data: value })) })),
      joins: id => id === "notes",
      read: async stream => [...this.rows(stream)].map(([id, data]) => ({ id, data })),
      apply: async (stream, records) => {
        const stored = new Map();
        for (const { id, data } of records) {
          if (data === null) { this.rows(stream).delete(id); continue; }
          const old = this.rows(stream).get(id), merged = id === "notes", value = merged ? { pages: [...new Set([...old?.pages || [], ...data.pages])].sort() } : structuredClone(data);
          this.rows(stream).set(id, value);
          stored.set(id, { data: value, merged });
        }
        return stored;
      },
      clear: async (stream, keep) => { for (const id of [...this.rows(stream).keys()]) if (!keep.has(id)) this.rows(stream).delete(id); return true; } } });
  }
  rows(stream) { if (!this.data.has(stream)) this.data.set(stream, new Map()); return this.data.get(stream); }
  say(stream, id) { this.rows(stream).set(`m:${id}`, { text: `line ${id}`, at: this.server.time }); }
  async clear(stream) { this.data.delete(stream); await this.book.drop(stream); if (!this.book.meta.clears.includes(stream)) this.book.meta.clears.push(stream); }
  view() { return canonical([...this.data].filter(([, rows]) => rows.size).sort().map(([stream, rows]) => [stream, [...rows].sort((a, b) => a[0] < b[0] ? -1 : 1)])); }
}
async function settle(devices) { for (let round = 0; round < 5; round += 1) for (const device of devices) { device.server.time += 10; await device.sync.run(); } }

test("the same content has the same mark whatever the key order", () => {
  assert.equal(mark({ a: 1, b: { c: [1, undefined], d: "x" }, e: undefined }), mark({ b: { d: "x", c: [1, null] }, a: 1 }));
  assert.notEqual(mark({ a: 1 }), mark({ a: 2 }));
});

test("a second device receives everything and nothing is sent back", async () => {
  const server = new Server(), one = new Device(server), two = new Device(server);
  for (let index = 0; index < 1000; index += 1) { server.time += 1; one.say("thread:a", index); }
  one.rows("shared").set("ui", { pinned: ["a"] });
  await one.sync.run();
  const { changed } = await two.sync.run(), head = server.head;
  assert.ok(changed);
  assert.equal(two.view(), one.view());
  await settle([one, two]);
  assert.equal(server.head, head, "an idle pair of devices uploads nothing");
});

test("settings already in the cloud win over a new device's defaults, notebooks are joined", async () => {
  const server = new Server(), one = new Device(server), two = new Device(server);
  server.time = 5000;
  one.rows("shared").set("ui", { size: "large" });
  one.rows("thread:a").set("notes", { pages: ["1", "2"] });
  await one.sync.run();
  server.time = 6000;
  one.rows("shared").set("ui", { size: "larger" });
  await one.sync.run();
  two.rows("shared").set("ui", { size: "normal" });
  two.rows("thread:a").set("notes", { pages: ["2", "3"] });
  await settle([two, one]);
  assert.equal(one.rows("shared").get("ui").size, "larger");
  assert.deepEqual(one.rows("thread:a").get("notes").pages, ["1", "2", "3"]);
  assert.equal(one.view(), two.view());
});

test("a lost reply does not store a block twice", async () => {
  const server = new Server(), one = new Device(server);
  one.say("thread:a", 1);
  server.lose = 1;
  await assert.rejects(one.sync.run());
  await one.sync.run();
  assert.equal(server.blocks.length, 1);
});

test("clearing reaches every device and keeps what was written afterwards", async () => {
  const server = new Server(), one = new Device(server), two = new Device(server);
  one.say("thread:a", "old");
  await settle([one, two]);
  server.time += 100;
  await one.clear("thread:a");
  server.time += 5;
  one.say("thread:a", "after");
  server.time += 5;
  await one.sync.run();
  assert.deepEqual([...one.rows("thread:a").keys()], ["m:after"], "this device keeps the line written between clearing and syncing");
  // The other one was offline: what it wrote before the clear goes, what it wrote later stays.
  server.time += 100;
  two.say("thread:a", "later");
  await settle([two, one]);
  assert.deepEqual([...two.rows("thread:a").keys()].sort(), ["m:after", "m:later"]);
  assert.equal(one.view(), two.view());
});

for (const cause of ["lost reply", "local write failure"]) test(`retrying a clear after ${cause} keeps the next device's new messages`, async () => {
  const server = new Server(), one = new Device(server), two = new Device(server);
  one.say("thread:a", "old");
  await settle([one, two]);
  server.time += 50;
  await one.clear("thread:a");
  const boundary = { through: 5, timeline: "ab1234567890" };
  one.book.meta.letterClears = { "thread:a":boundary };
  const clear = one.sync.remote.clear, save = one.book.save;
  if (cause === "lost reply") one.sync.remote.clear = async (...args) => { await clear(...args); throw Error("network_unavailable"); };
  else one.book.save = async () => { throw Error("storage_unavailable"); };
  await assert.rejects(one.sync.run(), /unavailable/);
  assert.deepEqual(one.book.meta.clears, ["thread:a"]);
  assert.equal(one.book.meta.epochs["thread:a"], undefined);
  assert.deepEqual(one.book.meta.letterClears["thread:a"],boundary);
  one.sync.remote.clear = clear;
  one.book.save = save;
  server.time += 50;
  await two.sync.run();
  two.say("thread:a", "new");
  await two.sync.run();
  const head = server.head;
  await settle([one, two]);
  assert.deepEqual([...one.rows("thread:a").keys()], ["m:new"]);
  assert.equal(one.view(), two.view());
  assert.equal(server.head, head);
  assert.equal(server.streams.get("thread:a").epoch, 1);
  assert.deepEqual(one.book.meta.clears, []);
  assert.deepEqual(one.book.meta.letterClears, {});
});

test("a queued clear cannot delete a replacement server copy", async () => {
  const server = new Server(), one = new Device(server);
  one.say("thread:a", "original");
  await one.sync.run();
  const backup = server.save();
  await one.clear("thread:a");
  server.restore(backup);
  const result = await one.sync.run();
  assert.equal(result.skippedClears, 1);
  assert.equal(server.streams.get("thread:a").epoch, 0);
  assert.deepEqual([...one.rows("thread:a").keys()], ["m:original"]);
  assert.deepEqual(one.book.meta.clears, []);
});

test("a concurrent clear during upload refreshes what the visitor sees", async () => {
  const server = new Server(), one = new Device(server);
  one.say("thread:a", "old");
  await one.sync.run();
  server.time += 10;
  one.say("thread:a", "racing");
  const push = one.sync.remote.push;
  one.sync.remote.push = async block => {
    one.sync.remote.push = push;
    server.time += 10;
    server.clear("thread:a");
    return push(block);
  };
  assert.ok((await one.sync.run()).changed);
  assert.equal(one.rows("thread:a").size, 0);
  assert.equal(server.blocks.length, 0);
});

test("a failed local clear cannot acknowledge a new generation", async () => {
  const server = new Server(), one = new Device(server);
  one.say("thread:a", "old");
  await one.sync.run();
  server.time += 50;
  server.clear("thread:a");
  const clear = one.sync.local.clear;
  one.sync.local.clear = async () => { throw Error("storage_unavailable"); };
  await assert.rejects(one.sync.run(), /storage_unavailable/);
  assert.equal(one.book.meta.epochs["thread:a"], undefined);
  one.sync.local.clear = clear;
  assert.ok((await one.sync.run()).changed);
  assert.equal(one.rows("thread:a").size, 0);
});

test("a server restored from a backup gets the missing part again", async () => {
  const server = new Server(), one = new Device(server), two = new Device(server);
  one.say("thread:a", 1);
  await settle([one, two]);
  const backup = server.save();
  server.time += 50;
  one.say("thread:a", 2);
  two.say("thread:b", 3);
  await settle([one, two]);
  server.restore(backup);
  await settle([one, two]);
  const three = new Device(server);
  await three.sync.run();
  assert.equal(three.view(), one.view());
  assert.equal(three.rows("thread:b").size, 1);
});

test("a page that only a lost device wrote survives", async () => {
  const server = new Server(), lost = new Device(server), kept = new Device(server);
  kept.rows("thread:a").set("notes", { pages: ["1"] });
  await settle([kept, lost]);
  server.time += 10;
  lost.rows("thread:a").set("notes", { pages: ["1", "lost"] });
  await lost.sync.run();
  server.time += 10;
  kept.rows("thread:a").set("notes", { pages: ["1", "mine"] });
  await kept.sync.run();
  const fresh = new Device(server);
  await fresh.sync.run();
  assert.deepEqual(fresh.rows("thread:a").get("notes").pages, ["1", "lost", "mine"]);
  assert.deepEqual(kept.rows("thread:a").get("notes").pages, ["1", "lost", "mine"]);
});

test("large UTF-8 records fit exactly, oversized records are visible and never marked as uploaded", async () => {
  const server = new Server(), device = new Device(server);
  const values = device.rows("thread:a");
  values.set("m:latin", { text: "x".repeat(420000) });
  values.set("m:cjk", { text: "雪".repeat(200000) });
  values.set("m:too-big", { text: "雪".repeat(333333) });
  values.set("m:normal", { text: "x" });
  const first = await device.sync.run();
  assert.equal(first.oversized, 1);
  assert.equal(first.sent, 3);
  assert.equal(server.blocks.length, 2);
  assert.ok(server.blocks.every(block => Buffer.byteLength(JSON.stringify(block.records)) <= 1000000));
  assert.equal(device.book.entries("thread:a").get("m:too-big").s, 0);
  assert.equal((await device.sync.run()).oversized, 1);
  values.set("m:too-big", { text: "short" });
  const next = await device.sync.run();
  assert.equal(next.oversized, 0);
  assert.equal(next.sent, 1);
});

test("random devices agree in the end", async () => {
  for (let seed = 1; seed <= 200; seed += 1) {
    let state = seed * 7919;
    const random = limit => { state = (state * 1103515245 + 12345) % 2147483648; return Math.floor(state / 2147483648 * limit); };
    const server = new Server(), devices = [1, 2, 3].map(() => new Device(server)), said = new Map();
    let backup = null, lines = 0;
    for (let step = 0; step < 120; step += 1) {
      server.time += 1 + random(40);
      const device = devices[random(3)], stream = `thread:${"abc"[random(3)]}`;
      const action = random(20);
      if (action < 9) { device.say(stream, ++lines); said.set(lines, stream); }
      else if (action < 11) device.rows("shared").set("ui", { size: random(5) });
      else if (action < 12) device.rows(stream).set("notes", { pages: [...device.rows(stream).get("notes")?.pages || [], String(random(9))].filter((page, index, all) => all.indexOf(page) === index).sort() });
      else if (action < 13) await device.clear(stream);
      else if (action === 13 && random(3) === 0) backup = server.save();
      else if (action === 14 && backup && random(4) === 0) { server.restore(backup); backup = null; }
      else if (action === 15) { server.lose = 1; await device.sync.run().catch(() => {}); server.lose = 0; }
      else await device.sync.run();
    }
    await settle(devices);
    const fresh = new Device(server);
    await fresh.sync.run();
    assert.equal(devices[1].view(), devices[0].view(), `seed ${seed}`);
    assert.equal(devices[2].view(), devices[0].view(), `seed ${seed}`);
    assert.equal(fresh.view(), devices[0].view(), `seed ${seed}: a new device`);
    const head = server.head;
    await settle(devices);
    assert.equal(server.head, head, `seed ${seed}: settled devices stay quiet`);
  }
});
