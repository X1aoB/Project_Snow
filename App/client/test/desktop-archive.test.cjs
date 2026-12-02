"use strict";

const assert = require("node:assert/strict");
const { createReadStream } = require("node:fs");
const fs = require("node:fs/promises");
const { createRequire } = require("node:module");
const os = require("node:os");
const path = require("node:path");
const { Readable } = require("node:stream");
const { pipeline } = require("node:stream/promises");
const test = require("node:test");

const fromBuilder = createRequire(require.resolve("app-builder-lib"));
const fromRebuild = createRequire(fromBuilder.resolve("@electron/rebuild"));
const fromGyp = createRequire(fromRebuild.resolve("node-gyp/package.json"));

test("builder archives work with both node-gyp header installation paths", async (t) => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "snow-desktop-archive-"));
  t.after(() => fs.rm(root, { recursive: true, force: true }));
  const source = path.join(root, "headers");
  const archive = path.join(root, "headers.tgz");
  const contents = "#define SYNTHETIC_HEADER 1\n";
  await fs.mkdir(source);
  await fs.writeFile(path.join(source, "fixture.h"), contents);
  await fs.writeFile(path.join(source, "ignored.txt"), "fixture");
  await fromBuilder("tar").create({ cwd: root, file: archive, gzip: true }, ["headers"]);

  const gypTar = fromGyp("tar");
  for (const method of ["local", "stream"]) {
    const cwd = path.join(root, method);
    await fs.mkdir(cwd);
    const options = { cwd, strip: 1, filter: (name) => name.endsWith(".h") };
    if (method === "local") {
      await gypTar.extract({ ...options, file: archive });
    } else {
      await pipeline(createReadStream(archive), gypTar.extract(options));
    }
    assert.deepEqual(await fs.readdir(cwd), ["fixture.h"]);
    assert.equal(await fs.readFile(path.join(cwd, "fixture.h"), "utf8"), contents);
  }

  const interrupted = Readable.from((async function* () {
    yield Buffer.alloc(1);
    throw new Error("fixture input interrupted");
  })());
  await assert.rejects(pipeline(interrupted, gypTar.extract({ cwd: root })), /fixture input interrupted/);
});
