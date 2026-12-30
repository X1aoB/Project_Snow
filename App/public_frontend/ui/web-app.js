// 网页版自己的事：断网提示、更新提示、主屏幕入口和安装说明。首屏完成后才加载。
import { h, icon, segmented, sheet, toast } from "/ui/dom.js";
import { buildIdentity } from "/modules/runtime.js";

const DISMISSED = "project-snow-public:dismissed-build";
const WORKER = "/sw.js";
const later = (ms, value) => new Promise(resolve => setTimeout(resolve, ms, value));

/** Opened from the home screen or the desktop, without the browser's own bars. */
export const standalone = () => navigator.standalone === true || matchMedia("(display-mode: standalone)").matches;
/** The ordinary page. The official apps have their own window, updates and offline page. */
const nativeShell = () => Boolean(window.SnowNative || window.SnowPhone || window.SnowDesktop ||
  window.ProjectSnowIOS || /\bElectron\//.test(navigator.userAgent));
const inBrowser = () => window.isSecureContext && window.top === window && !nativeShell();
export const canInstall = () => inBrowser() && !standalone();

// ---------- 离线入口 ----------
/** The release a worker belongs to, or "" when it does not answer. */
function releaseOf(worker) {
  if (!worker) return Promise.resolve("");
  return new Promise(resolve => {
    const { port1, port2 } = new MessageChannel();
    const done = value => { clearTimeout(timer); port1.close(); resolve(value); };
    const timer = setTimeout(done, 3500, "");
    port1.onmessage = ({ data }) => done(data?.type === "SNOW_VERSION" ? String(data.release || "") : "");
    worker.postMessage({ type: "SNOW_VERSION" }, [port2]);
  });
}

/** Asks for the newest worker and waits until it has been installed. It stays waiting until someone agrees. */
async function newestWorker(registration) {
  await registration.update();
  const coming = registration.installing;
  if (coming) await Promise.race([later(8000), new Promise(resolve => {
    const settled = () => { if (coming.state !== "installing") resolve(); };
    coming.addEventListener("statechange", settled);
    settled();
  })]);
  return registration.waiting;
}

/** The worker keeps no page and no answer. Only the notice for a failed connection depends on it. */
async function connectWorker(info) {
  const workers = navigator.serviceWorker;
  if (!workers || !info.release || !inBrowser() || !["/", "/index.html"].includes(location.pathname)) return null;
  if (info.worker) return await workers.register(WORKER, { scope: "/", updateViaCache: "none" }) || null;
  // This server has none. Leave nothing behind, but touch only our own.
  const old = await workers.getRegistration("/");
  if (old && [old.active, old.waiting, old.installing].some(worker => worker?.scriptURL === location.origin + WORKER)) await old.unregister();
  return null;
}

/** Puts the worker of one named release in charge. True when the page may be loaded again. */
async function changeWorker(registration, release) {
  const workers = navigator.serviceWorker;
  if (!registration || !release) return true;
  if (!registration.waiting && await releaseOf(workers.controller || registration.active) === release) return true;
  let next = registration.waiting;
  if (await releaseOf(next) !== release) next = await newestWorker(registration);
  if (await releaseOf(next) !== release) return false;
  // Listen first. A worker that is about to leave is not asked again.
  const changed = new Promise(resolve => workers.addEventListener("controllerchange", () => resolve(true), { once: true }));
  next.postMessage({ type: "SNOW_ACTIVATE", release });
  return await Promise.race([changed, later(6000, false)]) && await releaseOf(workers.controller) === release;
}

// ---------- 提示 ----------
export function startWebApp(host) {
  const place = document.querySelector(".banners");
  const words = h("span", { id: "build-update-copy" });
  const accept = h("button.btn.sm.primary", { id: "apply-build-update", onclick: () => void update() }, "更新");
  const offer = h("div.banner", { id: "build-update-banner", role: "status", hidden: true }, words, accept,
    h("button.ib.plain", { "aria-label": "稍后更新", onclick: dismiss }, icon("x")));
  const network = h("div.banner", { id: "network-banner", role: "status", hidden: true }, icon("cloud"),
    h("span", {}, "当前离线。可以看记录、写草稿。"));
  place.prepend(network, offer);

  let first = null, found = null, registration = null, reading = false, skipWorker = false;
  const identity = info => buildIdentity(info) + ":" + info.release;
  const paint = () => {
    network.hidden = navigator.onLine !== false;
    offer.hidden = !found || !network.hidden;
  };
  // A short drop of the signal should not move the page.
  let settling = 0;
  const connection = () => { clearTimeout(settling); settling = setTimeout(paint, navigator.onLine === false ? 700 : 0); };

  async function published() {
    const [build, web] = await Promise.all([
      host.api("/build-info", { timeoutMs: 8000, cache: "no-store" }),
      nativeShell() ? null : fetch("/pwa/version.json", { cache: "no-store", credentials: "omit", signal: AbortSignal.timeout(8000) })
        .then(answer => answer.ok ? answer.json() : null).catch(() => null)]);
    return { ...build, release: web?.release || "", worker: web?.worker_ready === true };
  }
  /** `broken`: a part of this page is gone from the server, usually because the site has just been replaced. */
  async function look({ broken = false } = {}) {
    if (document.hidden || reading || navigator.onLine === false) return;
    reading = true;
    try {
      const info = await published();
      if (!info.app_version) return;
      if (!first) {
        first = info;
        registration = await connectWorker(info).catch(() => null);
        return;
      }
      if (!["app_version", "revision", "release"].some(key => first[key] && info[key] && first[key] !== info[key])) return;
      if (!broken && identity(info) === host.tabPreferences.getItem(DISMISSED)) return;
      found = info;
      words.textContent = broken ? "网站刚更新过，刷新后才能打开这部分。会先保存草稿。" : "有新版本，更新前会先保存草稿。";
      paint();
      // Bring the new worker now, so that agreeing later takes no extra time.
      void registration?.update().catch(() => {});
    } catch { /* Whether there is something new never gets in the way of a conversation. */ }
    finally { reading = false; }
  }
  function dismiss() {
    if (found) host.tabPreferences.setItem(DISMISSED, identity(found));
    found = null;
    paint();
  }
  const reason = () => host.busy() ? "等她说完就能更新。" : window.projectSnowVoice?.speaking?.() ? "等这句话放完就能更新。" : "";
  /** Only the page where it was agreed to is loaded again, and only once. */
  async function update() {
    const wait = reason();
    if (wait) { toast(wait); return; }
    accept.disabled = true;
    try {
      document.activeElement?.blur?.(); // Ends a half-typed word, so the draft holds what is on the screen.
      host.cancelBackgroundSummaries();
      await host.saveDraftNow();
      await Promise.all([...host.state.threads.values()].map(thread => host.dbPutThread(thread)));
      const info = await published(); // It answers, so the page can be loaded again.
      if (!skipWorker && !await changeWorker(registration, info.release).catch(() => false)) {
        skipWorker = true; // Nothing of the page depends on the worker. The next click goes ahead without it.
        toast("更新还没准备好，草稿已保存。再点一次会直接刷新。");
        return;
      }
      const started = reason();
      if (started) { toast(started); return; }
      await host.saveDraftNow();
      location.reload();
    } catch { toast("现在更新不了，草稿还在。请检查网络后再试。"); }
    finally { accept.disabled = false; }
  }

  for (const type of ["online", "offline", "pageshow"]) addEventListener(type, connection);
  addEventListener("focus", () => void look());
  document.addEventListener("visibilitychange", () => { connection(); void look(); });
  addEventListener("snow-file-missing", () => void look({ broken: true }));
  setInterval(look, 300000);
  paint();
  void look();
}

// ---------- 安装说明 ----------
const SHARE = "M12 14.5v-11M8.4 7 12 3.5 15.6 7M8 10.5H6v10h12v-10h-2";
function shareMark() {
  const mark = icon("x"), path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  mark.setAttribute("viewBox", "0 0 24 24");
  path.setAttribute("d", SHARE);
  mark.replaceChildren(path);
  return mark;
}
const step = (line, note) => h("li", {}, h("b", {}, line), note && h("small", {}, note));
const GUIDES = {
  apple: ["iPhone、iPad", () => [
    step(["用 Safari 打开小吉终端，点分享按钮", shareMark()], "没看到就先点地址栏旁边的「⋯」。"),
    step("点「添加到主屏幕」", "没有这一项，就滑到最下面点「编辑操作」，把它加进来。"),
    step("打开「作为网页 App 打开」，再点「添加」", "没有这个开关，直接点「添加」。")]],
  android: ["安卓手机", () => [
    step("用 Chrome 打开小吉终端，点右上角的「⋮」", "其他浏览器在菜单里找，叫法可能不同。"),
    step("点「添加到主屏幕」或「安装应用」"),
    step("按提示确认", "桌面上会多出小吉终端的图标。")]],
  computer: ["电脑", () => [
    step("用 Chrome 或 Edge 打开小吉终端"),
    step("点地址栏右侧的安装图标", "没看到就在浏览器菜单里找「安装」。"),
    step("在 Mac 的 Safari 里，点「文件」→「添加到程序坞」")]]
};
const deviceKind = () => /Android/.test(navigator.userAgent) ? "android" :
  /iPhone|iPad|iPod/.test(navigator.userAgent) || /Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1 ? "apple" : "computer";

/** Safari gives a home screen app its own storage. Say so before anything is added, and promise nothing. */
function recordsAdvice(host, kind) {
  if (kind !== "apple") return "图标和浏览器用的是同一份记录。换浏览器才会看不到。Mac 的 Safari 例外，要先开启云端保存或导出备份。";
  const me = host.state.account?.signed_in ? host.state.account : null;
  const own = "登录状态可能要重新确认，自己填的 API Key 要再填一次。";
  if (me?.records?.enabled) return "记录存在你的账号里，在主屏幕那边登录后就能接着看。" + own;
  return "主屏幕上的小吉终端有自己的存储，这个浏览器里的记录不会跟过去。" +
    (host.state.config?.accounts?.enabled ? (me ? "先开启云端保存，或导出一份备份，再添加。" : "先登录并开启云端保存，或导出一份备份，再添加。") : "先导出一份备份，再添加。") + own;
}

export function openInstallGuide(host) {
  const steps = h("ol.step-list"), advice = h("p.note");
  const show = kind => {
    steps.replaceChildren(...GUIDES[kind][1]());
    advice.replaceChildren(h("b", {}, "先看看记录存在哪。"), recordsAdvice(host, kind));
  };
  const kind = deviceKind(), devices = segmented("设备", Object.entries(GUIDES).map(([key, [name]]) => [key, name]), kind, show);
  devices.classList.add("full");
  show(kind);
  const box = sheet({ title: "添加到主屏幕", note: "像应用一样从桌面打开，没有浏览器的地址栏。", className: "install-guide",
    body: [devices, steps, advice],
    foot: [h("button.btn", { onclick: () => { box.close(); host.go("page", "account"); } }, "检查记录"),
      h("button.btn.primary", { onclick: () => box.close() }, "知道了")] });
}
