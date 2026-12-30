"use strict";

const assert = require("node:assert/strict");
const path = require("node:path");
const test = require("node:test");
const { HOME, LOCAL, profile, isSite, allowedFrame, allowedRequest, externalLink, exportAllowed,
  installPermissions } = require("../shell/policy.cjs");
const { ORIGIN } = require("../shell/resources.cjs");
const { build, name, version } = require("../package.json");

test("stable application identity, isolated site state and per-user packages", () => {
  assert.equal(name, "project-snow-desktop");
  assert.equal(build.appId, "com.projectsnow.mvp");
  assert.equal(version, "2.1.0");
  assert.equal(profile("root"), path.join("root", name, "profiles", "public-v1"));
  assert.deepEqual(build.win.target, [{ target:"nsis", arch:["x64"] }]);
  assert.equal(build.nsis.perMachine, false);
  assert.equal(build.nsis.packElevateHelper, false);
  assert.equal(build.nsis.deleteAppDataOnUninstall, false);
  assert.equal(build.nsis.oneClick, true);
  assert.equal(build.electronFuses.onlyLoadAppFromAsar, true);
  assert.equal(build.electronFuses.enableEmbeddedAsarIntegrityValidation, true);
  assert.equal(build.electronFuses.runAsNode, false);
  assert.equal(build.win.signExecutable, false);
  assert.equal(build.publish, null);
});

test("exact public documents only, challenge frames cannot become the top page", () => {
  for (const part of ["", "#home", "index.html", "privacy/", "official/#trailer"])
    assert.equal(allowedFrame(HOME + part, true), true);
  const challenge = "https://challenges.cloudflare.com/cdn-cgi/challenge-platform/x";
  assert.equal(allowedFrame(challenge, false), true);
  assert.equal(allowedFrame("https://challenges.cloudflare.com/other", false), false);
  assert.equal(allowedFrame("https://example.test/", false), false);
  for (const url of [challenge, "http://localhost:8080/", "file:///index.html",
    "https://snow.xiaob.dev.evil.test/", "https://snow.xiaob.dev:444/", "http://snow.xiaob.dev/",
    "https://snow.xiaob.dev@outside.test/", "https://user@snow.xiaob.dev/", "blob:" + HOME,
    HOME + "downloads/x.exe", HOME + "?preview=1", HOME + "public/v2/account", "data:text/html,test",
    "javascript:alert(1)", LOCAL + "/offline", ""]) {
    assert.equal(isSite(url), false, url);
    assert.equal(allowedFrame(url, true), false, url);
  }
});

test("site requests keep API writes at their own origin, not arbitrary URLs", () => {
  const request = (url, method = "GET", initiatorOrigin = ORIGIN, resourceType = "xhr") =>
    allowedRequest({ url, method, initiatorOrigin, resourceType });
  for (const endpoint of ["public/v1/byok/session", "public/v2/account/login", "public/v2/messages"]) {
    assert.equal(request(HOME + endpoint, "POST"), true);
    assert.equal(request(HOME + endpoint, "POST", "https://challenges.cloudflare.com"), false);
    assert.equal(request(HOME + endpoint, "POST", "null"), false);
  }
  assert.equal(request("https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit"), true);
  assert.equal(request("https://outside.test/"), false);
  assert.equal(request("https://outside.test/", "POST"), false);
  assert.equal(request(HOME + "downloads/other.exe"), false);
  assert.equal(request(LOCAL + "/icon.png"), false);
  assert.equal(request(HOME + "privacy/", "POST"), false);
  assert.equal(request(HOME + "upgrade", "GET", ORIGIN, "webSocket"), false);
  assert.equal(externalLink("https://platform.openai.com/api-keys"), true);
  assert.equal(externalLink("https://platform.openai.com/api-keys?next=evil"), false);
  assert.equal(externalLink("shell:app"), false);
});

test("only user exports and the exact connector can open a save dialog", () => {
  const blob = "blob:" + HOME + "synthetic";
  for (const extension of ["txt", "json", "snow", "png"]) assert.equal(exportAllowed([blob], "备份." + extension), true);
  for (const name of ["run.exe", "../file.txt", "note.png:exec", "file\u202egnp.txt", "x.lnk", "x.cmd"])
    assert.equal(exportAllowed([blob], name), false);
  const connector = "snow-codex-connector.mjs";
  assert.equal(exportAllowed([HOME + "downloads/" + connector], connector), true);
  assert.equal(exportAllowed(["blob:https://outside.test/x"], "text.json"), false);
  assert.equal(exportAllowed([blob, HOME + "downloads/" + connector], connector), false);
});

test("native notification prompt is scoped to exact page, focus, support and explicit consent", async () => {
  let granted = false, focused = true, supported = true, calls = 0;
  const mock = {
    setPermissionCheckHandler(fn) { this.check = fn; },
    setPermissionRequestHandler(fn) { this.request = fn; },
    setDevicePermissionHandler(fn) { this.device = fn; },
    setDisplayMediaRequestHandler(fn) { this.screen = fn; },
  };
  const wc = { getURL: () => HOME, isDestroyed: () => false };
  const owner = () => ({ webContents:wc, isFocused: () => focused });
  const revoke = installPermissions(mock, owner, () => supported, async () => { calls++; return granted; });
  const main = { isMainFrame:true, requestingUrl: HOME };
  const request = (permission, details = main, contents = wc) =>
    new Promise(resolve => mock.request(contents, permission, resolve, details));
  const check = origin => mock.check(wc, "notifications", origin, main);
  for (const name of ["media", "geolocation", "clipboard-read", "screen-wake-lock", "fileSystem", "unknown"])
    assert.equal(await request(name), false);
  assert.equal(mock.device(), false);
  assert.deepEqual(await new Promise(resolve => mock.screen({}, resolve)), {});
  assert.equal(await request("notifications", { ...main, isMainFrame:false }), false);
  assert.equal(await request("notifications", { ...main, requestingUrl:HOME + "privacy/" }), false);
  assert.equal(await request("notifications", main, { ...wc }), false);
  focused = false;
  assert.equal(await request("notifications"), false);
  assert.equal(await request("clipboard-sanitized-write"), false);
  focused = true;
  supported = false;
  assert.equal(await request("notifications"), false);
  assert.equal(calls, 0);
  supported = true;
  assert.equal(await request("notifications"), false);
  assert.equal(check(ORIGIN), false);
  granted = true;
  assert.equal(await request("notifications"), true);
  assert.equal(check("https://outside.test"), false);
  assert.equal(check(HOME), true);
  focused = false;
  assert.equal(await request("notifications"), true);
  revoke();
  assert.equal(check(HOME), false);
});
