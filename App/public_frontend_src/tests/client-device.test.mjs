import test from "node:test";
import assert from "node:assert/strict";
import { clientDevice, desktopName } from "../../public_frontend/modules/client-device.mjs";

test("only a supported desktop shell has a native desktop label", () => {
  for (const [platform, label] of [["win32", "Windows"], ["darwin", "macOS"]]) {
    const win = { SnowDesktop: { platform, v: 1, version: "2.1.0" } };
    assert.equal(desktopName(win), label);
    assert.deepEqual(clientDevice({}, win), {platform: "desktop", device: label + " · 小吉终端"});
  }
  for (const info of [null, {}, { v: 1, platform: "linux", version: "2.1.0" },
    {v: 2, platform: "darwin", version: "2.1.0"}, { v:1, platform:"win32", version:"2.1.0 preview" }]) {
    assert.equal(clientDevice({}, { SnowDesktop: info }), null);
  }
});

test("mobile clients keep the existing account protocol", () => {
  assert.equal(clientDevice({ phoneLetters:{} }, {}).platform, "android");
  assert.deepEqual(clientDevice({ nativeNotifications:()=>{} }, {}), {platform:"web",device:"iOS · 小吉终端"});
});
