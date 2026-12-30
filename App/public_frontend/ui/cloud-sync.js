// 云端记录的合并规则，不碰页面也不碰具体的数据库。规则的来历在 docs/2.0.0/DB-1/HANDOFF.md。
// 本机始终留着完整的一份，服务器只是副本。先记下本机改了什么，再拉取，最后上传。
const MAX_RECORDS = 400, MAX_BYTES = 1000000, utf8 = new TextEncoder();

/** The same text for the same content, whatever order its keys were written in. */
export function canonical(value) {
  if (Array.isArray(value)) return `[${value.map(item => canonical(item === undefined ? null : item)).join(",")}]`;
  if (value && typeof value === "object") return `{${Object.keys(value).sort().filter(key => value[key] !== undefined).map(key => `${JSON.stringify(key)}:${canonical(value[key])}`).join(",")}}`;
  return JSON.stringify(value);
}
/** Only tells "changed" from "unchanged" on this device; nothing relies on it for safety. */
export function mark(value) {
  const text = canonical(value);
  let a = 0xdeadbeef, b = 0x41c6ce57;
  for (let index = 0; index < text.length; index += 1) {
    const code = text.charCodeAt(index);
    a = Math.imul(a ^ code, 2654435761);
    b = Math.imul(b ^ code, 1597334677);
  }
  a = Math.imul(a ^ (a >>> 16), 2246822507) ^ Math.imul(b ^ (b >>> 13), 3266489909);
  b = Math.imul(b ^ (b >>> 16), 2246822507) ^ Math.imul(a ^ (a >>> 13), 3266489909);
  return `${text.length.toString(36)}.${(b >>> 0).toString(36)}.${(a >>> 0).toString(36)}`;
}
/** A lost reply is answered by sending the same block again, so its ID comes from what is in it. */
async function blockId(...parts) {
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(parts.join("\n"))), 0, 16);
  hash[6] = hash[6] & 15 | 128;
  hash[8] = hash[8] & 63 | 128;
  const hex = [...hash].map(byte => byte.toString(16).padStart(2, "0")).join("");
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join("-");
}

// Standard runs and pagehide must send the same confirmed account inbox boundary.
// Older queues have no such boundary: zero is the only provably safe value.
export function clearBody(stream, expected, cursor, meta, records) {
  const body = { stream_id: stream, expected_epoch: expected, cursor };
  if (!stream.startsWith("thread:")) return body;
  const fixed = meta.letterClears?.[stream];
  if (!fixed && records?.letter_clear_through !== true) return body;
  const timeline = fixed?.timeline || records?.timeline;
  if (!body.cursor && /^[0-9a-f]{12}$/.test(timeline || "")) body.cursor = timeline + ".0";
  if (!body.cursor || fixed?.timeline && !body.cursor.startsWith(fixed.timeline + ".")) {
    throw Error("record_space_changed");
  }
  body.letter_through = Number.isSafeInteger(fixed?.through) && fixed.through >= 0 ? fixed.through : 0;
  return body;
}

/**
 * remote: pull(cursor), push(block), clear(stream, expectedEpoch, cursor)
 * local:  scan() -> [{ stream, records: [{ id, at, data }] }], read(stream), clear(stream, keep), joins(id),
 *         apply(stream, records) -> Map(id, { data as stored, merged: this side had something to add })
 * book:   what this device knows about the server copy. meta { cursor, epochs, clears }, entries(stream) -> Map(id, { v, h, s, gone }),
 *         streams(), note(stream, rows), drop(stream, ids), save()
 * An entry's v is when this device last changed the record, h marks its content, s says whether the server has it.
 */
export class CloudSync {
  constructor({ remote, local, book, now = Date.now }) { Object.assign(this, { remote, local, book, now }); }

  async run() {
    const { book } = this, first = !book.meta.cursor;
    this.oversized = 0;
    await this.observe(first);
    const clears = [...book.meta.clears];
    let skippedClears = 0;
    for (const stream of clears) if (!await this.clearEverywhere(stream)) skippedClears += 1;
    let changed = await this.pull(first) || clears.length > 0;
    let sent = 0;
    for (let attempt = 0; ; attempt += 1) {
      try { sent += await this.push(); break; }
      catch (error) {
        // Somebody cleared this conversation on another device in between: look again, then send what is left.
        if (error.message !== "stream_cleared" || attempt) throw error;
        changed = await this.pull(false) || changed;
      }
    }
    return { changed, sent, oversized: this.oversized, skippedClears };
  }

  /** Give every record that changed here its time. Before the first pull a record only has the time it was made. */
  async observe(first) {
    const { book } = this, now = this.now();
    for (const { stream, records } of await this.local.scan()) {
      const entries = book.entries(stream), rows = [];
      for (const { id, at, data } of records) {
        const old = entries.get(id), h = mark(data);
        if (old?.h === h && !old.gone) continue;
        rows.push([id, { v: first && !old ? Math.max(1, Math.min(now, Math.floor(at) || 1)) : Math.max(now, (old?.v || 0) + 1), h, s: 0 }]);
      }
      if (rows.length) await book.note(stream, rows);
    }
  }

  async clearEverywhere(stream) {
    const { book } = this, previous = book.meta, expected = previous.epochs[stream] || 0;
    let epoch;
    try { ({ epoch } = await this.remote.clear(stream, expected, previous.cursor)); }
    catch (error) {
      // A restore or a new server copy invalidates old delete requests. Read that timeline before doing anything else.
      if (error.message !== "record_space_changed") throw error;
    }
    const epochs = { ...previous.epochs };
    // If somebody cleared it again afterwards, apply their later clear during pull.
    if (epoch === expected + 1) epochs[stream] = epoch;
    const letterClears = { ...previous.letterClears };
    delete letterClears[stream];
    book.meta = { ...previous, epochs, letterClears, clears: previous.clears.filter(item => item !== stream) };
    try { await book.save(); }
    catch (error) { book.meta = previous; throw error; }
    return epoch !== undefined;
  }

  async pull(first) {
    const { book } = this;
    let changed = false, more = true;
    while (more) {
      const page = await this.remote.pull(book.meta.cursor);
      if (page.reset) {
        // Another timeline: the server was restored or switched off in between. It gets everything again.
        book.meta.backfill = true;
        book.meta.epochs = {};
        for (const stream of book.streams()) await book.note(stream, [...book.entries(stream)].filter(([, entry]) => !entry.gone).map(([id, entry]) => [id, { ...entry, s: 0 }]));
      }
      for (const { stream_id: stream, epoch, cleared_ms: time } of page.clears) {
        // Cleared from here: the old part is gone already, and what was written since must stay.
        if (book.meta.epochs[stream] === epoch) continue;
        const entries = book.entries(stream), old = [], keep = new Set();
        for (const [id, entry] of entries) {
          if (entry.v <= time) old.push(id); else keep.add(id);
        }
        changed = await this.local.clear(stream, keep) || changed;
        await book.drop(stream, old);
        // Only advance the generation once both the local deletion and bookkeeping succeeded.
        book.meta.epochs[stream] = epoch;
      }
      for (const block of page.blocks) changed = await this.merge(block.stream_id, block.records, first) || changed;
      book.meta.cursor = page.cursor;
      if (!page.more) delete book.meta.backfill;
      await book.save();
      more = page.more;
    }
    return changed;
  }

  async merge(stream, records, first) {
    const { book, local } = this, entries = book.entries(stream), wanted = [], rows = [];
    for (const record of records) {
      const old = entries.get(record.id), older = Boolean(old && record.data !== null && record.v < old.v);
      // A deletion is final; otherwise the later change wins, and the server's order settles a tie.
      // Records that are joined take what they lack from an older version too: its device may never come back.
      if (old?.gone || older && !local.joins(record.id)) continue;
      if (old && record.data !== null && old.h === mark(record.data)) {
        if (!older) rows.push([record.id, { v: record.v, h: old.h, s: 1 }]);
      } else {
        // Only an unseen ID after a successful baseline can describe a new arrival.
        const since = !old && !first && !book.meta.backfill && book.meta.at || 0;
        wanted.push({ ...record, older, since });
      }
    }
    if (wanted.length) {
      const stored = await local.apply(stream, wanted, { first });
      for (const { id, v, data, older } of wanted) {
        const kept = stored.get(id), old = entries.get(id);
        if (data === null) { rows.push([id, { v, h: "", s: 1, gone: true }]); continue; }
        if (kept === undefined) continue; // Not something this version understands; another device may.
        const h = mark(kept.data);
        if (older && h === old.h) continue;
        // This side had something to add: the result is one step newer than both, so later versions still count.
        rows.push([id, older || kept.merged && h !== mark(data) ? { v: Math.max(v, old?.v || 0) + 1, h, s: 0 } : { v, h, s: 1 }]);
      }
    }
    if (rows.length) await book.note(stream, rows);
    return wanted.length > 0;
  }

  // The exit buffer is local-only until pagehide. Reuse the exact same
  // identifiers as a normal push and never mark an unacknowledged row sent.
  async push({ stage = null, limit = MAX_BYTES } = {}) {
    const { book } = this;
    let sent = 0;
    this.oversized = 0;
    for (const stream of book.streams()) {
      const waiting = [...book.entries(stream)].filter(([, entry]) => !entry.s && !entry.gone);
      if (!waiting.length) continue;
      const data = new Map((await this.local.read(stream)).map(record => [record.id, record.data])), epoch = book.meta.epochs[stream] || 0;
      let batch = [], size = 2; // The empty JSON array already takes two bytes.
      const send = async () => {
        if (!batch.length) return;
        const block = batch;
        batch = [];
        size = 2;
        const payload = { block_id: await blockId(stream, epoch, canonical(block)), stream_id: stream, epoch, records: block };
        if (stage) { stage(payload); return; }
        await this.remote.push(payload);
        await book.note(stream, block.map(record => [record.id, { v: record.v, h: mark(record.data), s: 1 }]));
        sent += block.length;
      };
      for (const [id, entry] of waiting.sort((a, b) => a[1].v - b[1].v)) {
        const value = data.get(id);
        if (value === undefined) continue; // Pruned here since; the server keeps or never had it.
        const record = { id, v: mark(value) === entry.h ? entry.v : Math.max(this.now(), entry.v + 1), data: value };
        const length = utf8.encode(canonical(record)).length;
        if (length + 2 > limit) { this.oversized += 1; continue; }
        if (batch.length >= MAX_RECORDS || size + length + 1 > limit) await send();
        size += length + (batch.length ? 1 : 0);
        batch.push(record);
      }
      await send();
    }
    return sent;
  }
}
