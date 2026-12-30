"use strict";

const { app, dialog, Menu, protocol, session, shell } = require("electron");
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const { version } = require("./package.json");
const { updateMenu } = require("./shell/update-menu.cjs");
const { Resources } = require("./shell/resources.cjs");
const { createWindow, installSession, restore } = require("./shell/window.cjs");
const { profile, isSite } = require("./shell/policy.cjs");

const verify = app.commandLine.hasSwitch("verify-offline");
const location = verify ? fs.mkdtempSync(path.join(os.tmpdir(), "xiaoji-offline-")) : profile(app.getPath("appData"));
fs.mkdirSync(location, { recursive: true });
app.setPath("userData", location);
app.setPath("sessionData", location);
app.setName("小吉终端");
app.enableSandbox();
if (process.platform === "win32" && !verify) app.setAppUserModelId("com.projectsnow.mvp");
protocol.registerSchemesAsPrivileged([{ scheme: "snow-desktop", privileges: { standard: true, secure: true } }]);

let current;
function openResources() {
  try {
    const generated = path.join(__dirname, "generated");
    const file = path.join(app.isPackaged ? process.resourcesPath : generated, "resident", "resources.bin");
    const index = JSON.parse(fs.readFileSync(path.join(generated, "index.json")));
    const assets = session.fromPartition("desktop-repairs", { cache: false });
    if (verify) assets.enableNetworkEmulation({ offline: true });
    return new Resources(index, file, path.join(location, "repairs"),
      (url, options) => assets.fetch(url, options));
  } catch { return null; }
}

function menu(controller, resources, revoke) {
  const { win, connect } = controller;
  const reconnect = async () => {
    if (isSite(win.webContents.getURL())) {
      const { response } = await dialog.showMessageBox(win, {
        message: "重新打开小吉终端首页？", detail: "尚未保存的内容可能丢失。已发送的请求请核对记录与用量，请勿重复发送。",
        buttons: ["取消", "重新连接"], cancelId: 0, defaultId: 0,
      });
      if (response !== 1) return;
    }
    await connect();
  };
  const about = () => {
    const stats = resources?.stats;
    return dialog.showMessageBox(win, {
      message: "小吉终端 · 桌面版 " + version,
      detail: [
        "正式站点 https://snow.xiaob.dev/",
        stats ? `本地素材 ${resources.entries.size} 件。本次读取 ${stats.hits} 次，修复 ${stats.repaired} 件，复用修复 ${stats.reused} 次，失败 ${stats.failed} 次。`
          : "素材索引未通过验证，请使用可信安装包修复。",
        "预览版数据保留在原位置。需要转入记录时，请先从旧版导出，再在本版设置中核对备份、同步选项和导入范围。",
        "系统通知只在本次运行获准且网页已开启时可用。退出终端后停止，不会主动执行后台模型调用。",
      ].join("\n\n"),
    });
  };
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    { label: "小吉终端", submenu: [
      { label: "关于与本机素材", click: about },
      ...updateMenu(win, { dialog, shell, session }),
      { label: "重新连接", accelerator: "CmdOrCtrl+R", click: reconnect },
      { label: "停用本次通知", click: () => { revoke(); } },
      { type: "separator" }, { role: "quit", label: "退出小吉终端" },
    ] },
    { label: "编辑", submenu: [
      { role: "undo", label: "撤销" }, { role: "redo", label: "重做" }, { type: "separator" },
      { role: "cut", label: "剪切" }, { role: "copy", label: "复制" },
      { role: "paste", label: "粘贴" }, { role: "selectAll", label: "全选" },
    ] },
    { label: "显示", submenu: [
      { role: "resetZoom", label: "实际大小" }, { role: "zoomIn", label: "放大" },
      { role: "zoomOut", label: "缩小" }, { role: "togglefullscreen", label: "全屏" },
      { role: "minimize", label: "最小化" },
    ] },
  ]));
}

// Diagnostic mode is intentionally offline, hidden and confined to a fresh
// temporary profile. No test URL, certificate flag or renderer IPC is accepted.
async function inspectOffline(controller, resources) {
  const { win, recover } = controller;
  await recover("offline");
  const ok = await win.webContents.executeJavaScript(`document.querySelector("img").naturalWidth === 1024 &&
    document.querySelector("a").textContent === "重新连接" &&
    typeof require === "undefined" && typeof process === "undefined" && !window.SnowDesktop`);
  if (!ok || !resources || !win.webContents.debugger.isAttached()) throw new Error("Offline check failed");
  const entry = resources.entry;
  if (!await resources.get(entry) || resources.stats.hits !== 1) throw new Error("Archive check failed");
  console.log(JSON.stringify({ status: "ok", version, packaged: app.isPackaged, electron: process.versions.electron,
    platform: process.platform, arch: process.arch, entries: resources.entries.size, offline: true }));
  app.exit(0);
}

async function start() {
  const browser = session.fromPartition(verify ? "offline-test" : "persist:site-v1");
  if (verify) browser.enableNetworkEmulation({ offline: true });
  const revoke = installSession(browser, () => current?.win);
  const resources = openResources();
  async function open() {
    const controller = createWindow(browser, resources, verify);
    current = controller;
    controller.win.once("closed", () => {
      revoke();
      if (current === controller) current = null;
    });
    if (!verify) menu(controller, resources, revoke);
    const ready = await controller.prepare();
    if (verify) return inspectOffline(controller, resources);
    if (ready && !controller.win.isDestroyed()) await controller.connect();
  }
  app.on("activate", () => {
    if (current) restore(current.win);
    else void open().catch(fail);
  });
  await open();
}

function fail() {
  if (!verify) dialog.showErrorBox("小吉终端", "桌面版未能启动。请保留本机数据，使用可信安装包修复。");
  app.exit(1);
}

if (!verify && !app.requestSingleInstanceLock()) app.quit();
else {
  app.on("second-instance", () => restore(current?.win));
  app.on("window-all-closed", () => { if (process.platform !== "darwin") app.quit(); });
  app.whenReady().then(start).catch(fail);
}
