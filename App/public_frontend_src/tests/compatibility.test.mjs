import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createContext, runInContext } from "node:vm";

const script = readFileSync(new URL("../../public_frontend/modules/compatibility.mjs", import.meta.url), "utf-8");

function legacy() {
  const isolated = createContext({ DOMException, Blob, setTimeout });
  const run = source => runInContext(source, isolated);
  run(`
    delete Object.hasOwn;
    delete String.prototype.at;
    delete Array.prototype.at;
    delete Object.getPrototypeOf(Uint8Array.prototype).at;
    delete Array.prototype.findLast;
    delete Array.prototype.findLastIndex;
    globalThis.crypto = { getRandomValues: arr => arr.fill(255) };
    globalThis.AbortSignal = class { aborted=false; };
    globalThis.AbortController = class {
      signal=new AbortSignal();
      abort() { this.signal.aborted=true; }
    };
    globalThis.HTMLElement = class {
      contains(el) { return el === this; }
      blur() { document.activeElement = null; }
      toggleAttribute(attr, flag) { this.blocked = flag; }
      hasAttribute(attr) { return this.blocked; }
      closest() { return this.blocked ? this : null; }
    };
    globalThis.document = { addEventListener: (type, fn) => document[type] = fn };
  `);
  run(script);
  return run;
}

test("legacy indexing and own properties work without overriding native APIs", () => {
  const run = legacy();
  assert.ok(run(`
    const a = [0,1,2,3]; a[-1]="bad";
    a.at(-5)===undefined && a.at(-1)===3 && a.at(-2.4)===2 && "雪花".at(-1)==="花" &&
    new Uint8Array([4,2]).at(-1)===2 && a.findLast((v,i)=>i<2)===1 &&
    a.findLastIndex(function(v) { return v===this.v; },{v:2})===2 &&
    !Object.hasOwn(Object.create({a:1}),"a") && !Object.keys(Array.prototype).includes("at")
  `));
  assert.match(run("crypto.randomUUID()"), /^ffffffff-ffff-4fff-bfff-ffffffffffff$/);
  const modern = createContext({ structuredClone, crypto: { randomUUID: () => "native" } });
  runInContext("const prev=[Array.prototype.at, Object.hasOwn, structuredClone]", modern);
  runInContext(script, modern);
  assert.ok(runInContext(`
    crypto.randomUUID()==="native" && prev[0]===Array.prototype.at &&
    prev[1]===Object.hasOwn && prev[2]===structuredClone
  `, modern));
});

test("retry snapshots preserve aliases, sparse arrays, binary views and inert own keys", async () => {
  const run = legacy();
  assert.ok(run(`
    const buf=new ArrayBuffer(7), view=new DataView(buf,2,3), bytes=new Uint8Array(buf);
    view.setUint8(2,9);
    const original={arr:[0,,undefined], view, bytes, now:new Date(6), map:new Map(),
      blob:new Blob(["abc"], {type:"application/json"}), ...JSON.parse('{"__proto__":{"shouldNotExist":true}}')};
    original.map.set(original,new Set([original]));
    const copy = structuredClone(original);
    bytes[4]=3;
    copy!==original && copy.view.buffer===copy.bytes.buffer && copy.bytes[4]===9 &&
    copy.view.byteOffset===2 && copy.view.byteLength===3 && copy.now.getTime()===6 &&
    !(1 in copy.arr) && 2 in copy.arr && copy.map.get(copy).has(copy) &&
    Object.hasOwn(copy,"__proto__") && !copy.shouldNotExist && !({}).shouldNotExist &&
    copy.blob!==original.blob && copy.blob.type===original.blob.type
  `));
  assert.equal(await run("copy.blob.text()"), "abc");
  for (const source of ["structuredClone(()=>{})", "structuredClone(buf, {transfer:[buf]})", "structuredClone(new WeakMap())"])
    assert.throws(() => run(source), { name: "DataCloneError" });
});

test("legacy timeouts and inert regions prevent late input", async () => {
  const run = legacy();
  assert.ok(run(`
    const el=new HTMLElement(); document.activeElement=el; el.inert=true;
    const flags=[];
    document.click({type:"click",target:el,preventDefault(){flags.push(1)},stopImmediatePropagation(){flags.push(2)}});
    const prevented=el.inert && document.activeElement===null && flags.join()==="1,2";
    el.inert=false;
    document.keydown({type:"keydown",target:el});
    prevented && !el.inert;
  `));
  run("const signal=AbortSignal.timeout(1); signal.throwIfAborted()");
  await new Promise(resolve => setTimeout(resolve, 12));
  assert.throws(() => run("signal.throwIfAborted()"), { name: "TimeoutError" });
  assert.throws(() => run("AbortSignal.timeout(-1)"), { name: "RangeError" });
});
