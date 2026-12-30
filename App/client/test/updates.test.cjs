"use strict";

const assert = require("node:assert/strict");
const os = require("node:os");
const path = require("node:path");
const fs = require("node:fs");
const crypto = require("node:crypto");
const test = require("node:test");
const { sha } = require("../shell/manifest.cjs");
const { target, select, save, TRUST } = require("../shell/updates.cjs");

// Ephemeral test identity only. No signing material is stored or read.
const keys = crypto.generateKeyPairSync("ed25519");
const key = keys.publicKey.export({ type:"spki", format:"der" }).toString("base64");
const platform = target("win32", "x64");
const file = Buffer.from("synthetic fixture");
const now = Math.floor(Date.now() / 1000);
function release(version) {
  return { version, file:`Xiaoji-${version}-win32-x64.exe`, bytes:file.length,
    sha256:sha(file), notes:"测试说明" };
}
const payload = {
  schema:"project-snow-desktop-updates-1", appId:"com.projectsnow.mvp", platform:"win32", arch:"x64",
  issuedAt:now - 60, expiresAt:now + 3600, current:release("2.10.0"), previous:release("2.1.0"),
};

function signed(value) {
  const raw = Buffer.from(JSON.stringify(value));
  return {
    data:raw.toString("base64"),
    signature:crypto.sign(null, raw, keys.privateKey).toString("base64"),
  };
}
const read = (data = payload, installed = "2.1.0", rollback = false, identity = key) =>
  select(async (url, options) => {
    assert.equal(url, "https://snow.xiaob.dev/downloads/desktop/win32/x64/current.json");
    assert.equal(options.credentials, "omit");
    assert.equal(options.redirect, "error");
    return Response.json(signed(data));
  }, platform, identity, installed, rollback);

test("verified update and explicit rollback are distinct, numeric and platform-specific", async () => {
  assert.equal(TRUST.key, null);
  assert.throws(() => target("win32","arm64"));
  assert.throws(() => target("linux","x64"));
  assert.equal(target("darwin","arm64").extension, "dmg");
  assert.equal((await read()).version, "2.10.0");
  assert.equal(await read(payload,"2.10.0"), null);
  assert.equal(await read(payload,"2.11.0"), null);
  assert.equal(await read(payload,"2.1.0",true), null);
  assert.equal((await read(payload,"2.10.0",true)).version, "2.1.0");
  await assert.rejects(read(payload,"2.1.0",false, null));
});

test("reject tampered, oversized, foreign, expired and malformed metadata", async () => {
  const tampered = signed(payload);
  tampered.data = signed({ ...payload, previous:null }).data;
  await assert.rejects(select(async () => Response.json(tampered), platform, key, "2.1.0"));
  await assert.rejects(select(async () => new Response("x".repeat(65537)), platform, key, "2.1.0"));
  for (const change of [{ appId:"other" }, { platform:"darwin" }, { arch:"arm64" },
    { issuedAt:now + 500 }, { expiresAt:now - 1 }, { expiresAt:now + 365 * 86400 }]) {
    await assert.rejects(read({ ...payload, ...change }));
  }
  for (const change of [{ file:"../outside.exe" }, { file:"Xiaoji-2.10.0-darwin-arm64.dmg" },
    { file:"https://outside.test/app.exe" }, { version:"02.10.0" }, { sha256:"00" },
    { bytes:0 }, { bytes:2 ** 32 }, { notes:"bad\u202etext" }]) {
    await assert.rejects(read({ ...payload, current:{ ...payload.current, ...change } }));
  }
  await assert.rejects(read({ ...payload, previous:release("2.10.1") }));
});

test("only a verified complete installer is saved, never launched or overwritten", async t => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "snow-update-"));
  t.after(() => fs.rmSync(dir, { recursive:true, force:true }));
  const selected = await read();
  assert.equal(Object.isFrozen(selected), true);
  const download = async (url, options) => {
    assert.equal(url, platform.directory + selected.file);
    assert.equal(options.redirect, "error");
    assert.equal(options.credentials, "omit");
    return new Response(file);
  };
  const platformVerified = async staged => fs.readFileSync(staged).equals(file);
  await assert.rejects(save(download, { ...selected }, dir, platformVerified));
  await assert.rejects(save(download, selected, dir, async () => false));
  for (const sample of [file.subarray(1), Buffer.alloc(file.length), Buffer.alloc(file.length + 1)]) {
    await assert.rejects(save(async () => new Response(sample), selected, dir, platformVerified));
  }
  assert.deepEqual(fs.readdirSync(dir), []);
  const destination = await save(download, selected, dir, platformVerified);
  assert.equal(destination, path.join(dir, selected.file));
  assert.deepEqual(fs.readFileSync(destination), file);
  fs.writeFileSync(destination, "old");
  await assert.rejects(save(download, selected, dir, platformVerified));
  assert.equal(fs.readFileSync(destination, "utf8"), "old");
  assert.deepEqual(fs.readdirSync(dir), [selected.file]);
});

test("unsigned internal builds never query a feed and only open the fixed site after confirmation", async () => {
  const { updateMenu } = require("../shell/update-menu.cjs");
  const opened = [];
  let choice = 0, contacts = 0;
  const items = updateMenu({ isDestroyed: () => false, setProgressBar: () => {} }, {
    dialog:{ showMessageBox: async (_owner, options) => {
      assert.equal(options.defaultId, 0);
      return { response: choice };
    } },
    shell:{ openExternal: url => opened.push(url) },
    session:{ fromPartition: () => { contacts++; throw new Error("unexpected network"); } },
  });
  await items[0].click();
  assert.deepEqual(opened, []);
  choice = 1;
  await items[1].click();
  assert.deepEqual(opened, ["https://snow.xiaob.dev/official/"]);
  assert.equal(contacts, 0);
});
