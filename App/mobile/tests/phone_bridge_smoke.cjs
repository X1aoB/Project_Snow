// Browser-only Android smoke test. Playwright fulfills two exact resources
// from memory. No credentials, network navigation, real gallery or backend.
"use strict";
const fs = require("node:fs"), path = require("node:path"), assert = require("node:assert/strict");
const [runner, executablePath, assets] = process.argv.slice(2);
if (!runner || !executablePath || !assets) throw Error("Pass Playwright package, browser and assets paths");
const {chromium} = require(path.resolve(runner));
const asset = name => fs.readFileSync(path.resolve(assets, name), "utf8");
const origin = "https://snow.xiaob.dev";
const entry = '<!doctype html><html data-tone="dark"><head>' +
  '<meta name="viewport" content="width=device-width,initial-scale=1"></head><body>' +
  '<main id="chat-app" data-view="home" data-channel="text"><div class="composer"><textarea></textarea></div>' +
  '<div aria-selected="true"><span class="portrait"><img alt=""></span></div>' +
  '<button id="choose">Pick</button><input id="photo" type="file" ' +
  'accept="image/png,image/jpeg,image/webp" hidden></main></body></html>';
const channel = "window.SnowNative={postMessage:m=>window.events.push(JSON.parse(m).op)};window.events=[];";
const challenge = "11111111-1111-4111-8111-111111111111";
const guard = asset("letter.js").replace("__LETTER_CHALLENGE__", challenge).replace("__LETTER_MODE__", "live");
const bridge = guard + "\n" + asset("phone.js");
const prelude = fs.readFileSync(path.resolve(__dirname,
  "../android/app/src/release/java/com/projectsnow/mobile/LetterPage.kt"), "utf8")
  .match(/fun prelude\(\) = """([\s\S]*?)"""/)[1].replace("${Policy.ORIGIN}",origin).replace("$cold","false");

async function probe(browser, late) {
  const context = await browser.newContext({isMobile:true,hasTouch:true,locale:"zh-CN",
    deviceScaleFactor:2,viewport:{width:360,height:780}});
  try {
    const page = await context.newPage();
    page.setDefaultTimeout(7000);
    const errors = [];
    page.on("pageerror", error => errors.push(error.name));
    await page.route("**/*", route => {
      const url = route.request().url();
      if (url === origin + "/") return route.fulfill({contentType:"text/html",body:entry});
      if (url === origin + "/__snow_android/13/phone.css")
        return route.fulfill({contentType:"text/css",body:asset("phone.css")});
      return route.abort();
    });
    await page.addInitScript(channel + (late ? prelude : bridge));
    await page.goto(origin + "/");
    if (late) {
      assert.equal(await page.evaluate(() => SnowPhone.pendingBridge && !SnowPhone.letterAllowed()),true);
      await page.evaluate(bridge);
    }
    await page.waitForFunction(() => events.includes("phoneLayout"));
    assert.equal(await page.evaluate(() => {
      document.querySelector("#choose").onclick = () => document.querySelector("#photo").click();
      return Object.isFrozen(SnowPhone) && !SnowPhone.letterWorker && SnowPhone.accountLetters &&
        !SnowPhone.consumePhoto() && !SnowPhone.letterAllowed("unconfirmed",1);
    }),true);
    const [chooser] = await Promise.all([page.waitForEvent("filechooser"),page.click("#choose")]);
    assert.equal(chooser.isMultiple(),false);
    assert.equal(await page.evaluate(() => SnowPhone.consumePhoto() && !SnowPhone.consumePhoto()),true);
    const png = await page.evaluate(() => {
      const canvas = document.createElement("canvas");
      canvas.width = canvas.height = 1;
      const ctx = canvas.getContext("2d");
      ctx.fillStyle = "#c86234";
      ctx.fillRect(0,0,1,1);
      return canvas.toDataURL("image/png").split(",")[1];
    });
    await chooser.setFiles({name:"pixel.png",mimeType:"image/png",buffer:Buffer.from(png,"base64")});
    assert.equal(await page.evaluate(async () => {
      const files = document.querySelector("#photo").files;
      if (files.length !== 1 || files[0].type !== "image/png") return false;
      const image = document.querySelector(".portrait img"), url = URL.createObjectURL(files[0]);
      try {
        image.src = url;
        await image.decode();
        const style = getComputedStyle(image);
        return image.naturalWidth === 1 && style.filter === "none" && style.mixBlendMode === "normal";
      } finally { URL.revokeObjectURL(url); }
    }),true);
    await page.focus("textarea");
    await page.evaluate(() => SnowPhone.insets(0,0,480));
    await page.waitForFunction(() => document.documentElement.style.getPropertyValue("--phone-ime")==="240px");
    assert.equal(await page.evaluate(() => document.querySelector("textarea").offsetHeight >= 44),true);
    await page.setViewportSize({width:360,height:540});
    await page.waitForFunction(() => document.documentElement.style.getPropertyValue("--phone-ime")==="0px");
    assert.deepEqual(errors,[]);
  } finally { await context.close(); }
}

(async () => {
  const browser = await chromium.launch({executablePath,args:["--disable-gpu","--disable-background-networking",
    "--disable-component-update","--disable-sync","--disable-domain-reliability",
    "--host-resolver-rules=MAP * ~NOTFOUND"]});
  try {
    for (const late of [true,false]) await probe(browser,late);
    console.log("Browser",browser.version(),"passed both Android bridge paths");
  } finally { await browser.close(); }
})().catch(error => {
  console.error(error.name, String(error.stack).split("\n").find(line => line.includes("at probe (")) || "");
  process.exitCode = 1;
});
