"use strict";

const path = require("node:path");
const { BrowserWindow, Notification, dialog, shell } = require("electron");
const { version } = require("../package.json");
const { installPages, ICON_PATH } = require("./pages.cjs");
const { installResources } = require("./resources.cjs");
const { HOME, LOCAL, allowedFrame, allowedRequest, isSite, exportAllowed, externalLink, installPermissions } =
  require("./policy.cjs");

async function confirmNotifications(win) {
  const { response } = await dialog.showMessageBox(win, {
    type: "question", message: "允许小吉终端在本次运行中显示提醒？",
    detail: "网页在后台时可以显示消息和约定提醒，不显示聊天正文。通知不会开启后台模型调用。系统通知设置和免打扰仍可能阻止提醒。",
    buttons: ["暂不开启", "允许提醒"], defaultId: 0, cancelId: 0,
  });
  return response === 1;
}

function installSession(session, owner) {
  installPages(session);
  session.webRequest.onBeforeRequest((details, callback) => callback({ cancel: !allowedRequest(details) }));
  session.on("will-download", (event, item, contents) => {
    if (!contents || contents !== owner()?.webContents || !isSite(contents.getURL(), true) ||
        !exportAllowed(item.getURLChain(), item.getFilename())) {
      event.preventDefault();
      return;
    }
    item.setSaveDialogOptions({ title: "选择保存位置" });
  });
  return installPermissions(session, owner, () => Notification.isSupported(), confirmNotifications);
}

function restore(win) {
  if (!win || win.isDestroyed()) return;
  if (win.isMinimized()) win.restore();
  win.show();
  win.focus();
}

async function external(win, url) {
  if (!externalLink(url) || !isSite(win.webContents.getURL()) || !win.isFocused()) return;
  const { response } = await dialog.showMessageBox(win, {
    type: "question", message: "用系统浏览器打开外部网站？", detail: url,
    buttons: ["取消", "打开网站"], defaultId: 0, cancelId: 0,
  });
  if (response === 1 && !win.isDestroyed() && isSite(win.webContents.getURL())) await shell.openExternal(url);
}

function createWindow(session, resources, hidden = false) {
  const win = new BrowserWindow({
    width: 1280, height: 900, minWidth: 360, minHeight: 560,
    show: false, skipTaskbar: hidden, title: "小吉终端", icon: ICON_PATH, backgroundColor: "#eef4fa",
    webPreferences: {
      session, preload: path.resolve(__dirname, "..", "preload.js"),
      additionalArguments: ["--snow-version=" + version],
      contextIsolation: true, sandbox: true, webSecurity: true, nodeIntegration: false,
      nodeIntegrationInSubFrames: false, nodeIntegrationInWorker: false, webviewTag: false,
      allowRunningInsecureContent: false, navigateOnDragDrop: false, devTools: false,
      spellcheck: false, autoplayPolicy: "document-user-activation-required",
    },
  });
  const contents = win.webContents;
  let generation = 0, timeout;
  const local = kind => win.loadURL(LOCAL + "/" + kind);
  function recover(kind) {
    if (win.isDestroyed()) return;
    clearTimeout(timeout);
    generation++;
    return local(kind).catch(() => {});
  }
  async function connect() {
    const id = ++generation;
    clearTimeout(timeout);
    if (!resources || !contents.debugger.isAttached() && !await attach()) return recover("resources");
    if (id !== generation || win.isDestroyed()) return;
    timeout = setTimeout(() => {
      if (generation === id && !win.isDestroyed()) {
        contents.stop();
        void recover("offline");
      }
    }, 25000);
    try {
      await win.loadURL(HOME);
    } catch {
      if (generation === id && !win.isDestroyed()) await recover("offline");
    } finally {
      if (generation === id) clearTimeout(timeout);
    }
  }
  async function attach() {
    if (!resources) return false;
    try {
      await installResources(contents, resources, url => {
        // Never replace a live conversation just because one portrait failed.
        if (!contents.isDestroyed() && (/^\/app\.[a-f0-9]{16}\.js$/.test(url) ||
            contents.isLoadingMainFrame() && /\.(?:m?js|css)$/.test(url))) void recover("resources");
      });
      contents.debugger.once("detach", () => {
        if (!win.isDestroyed() && !contents.isDestroyed()) void recover("interrupted");
      });
      return true;
    } catch {
      return false;
    }
  }
  async function prepare() {
    await local("connecting");
    if (!hidden) win.show();
    const ready = await attach();
    if (!ready) await recover("resources");
    return ready;
  }
  contents.setWindowOpenHandler(({ url }) => {
    void external(win, url).catch(() => {});
    return { action: "deny" };
  });
  contents.on("will-attach-webview", event => event.preventDefault());
  contents.on("will-frame-navigate", event => {
    if (event.isMainFrame && contents.getURL().startsWith(LOCAL + "/")) {
      event.preventDefault();
      if (event.url === HOME) void connect();
    } else if (!allowedFrame(event.url, event.isMainFrame)) {
      event.preventDefault();
      if (event.isMainFrame) void external(win, event.url).catch(() => {});
    }
  });
  contents.on("will-redirect", event => {
    if (!allowedFrame(event.url, event.isMainFrame)) event.preventDefault();
  });
  contents.on("did-navigate", (_event, url, status) => {
    if (isSite(url) && status >= 400) void recover("offline");
  });
  contents.on("did-fail-load", (_event, error, _description, url, main) => {
    if (main && error !== -3 && isSite(url)) void recover("offline");
  });
  contents.on("render-process-gone", () => { void recover("interrupted"); });
  contents.on("focus", () => { if (win.isMinimized()) restore(win); });
  win.on("closed", () => { generation++; clearTimeout(timeout); });
  return { win, connect, prepare, recover };
}

module.exports = { createWindow, installSession, restore };
