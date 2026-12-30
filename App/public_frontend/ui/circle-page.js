// Reuses the full-screen container, never the settings rail or its navigation history.
import { h, icon } from "/ui/dom.js";
import { circleAccountReady, circleEnabled, circleNames, TITLE } from "/modules/circles.mjs";
import { mountCircle } from "/ui/circles.js";
import { empty } from "/ui/parts.js";

let page;
export function showCircles(host, root, name, initiator) {
  const hash = "#circles/" + name;
  if (page?.current()) return;
  page?.close();
  const { state } = host, names = circleNames(state);
  const statistics = root.querySelector("#snow-statistics-settings-host");
  if (statistics) { statistics.hidden = true; document.body.append(statistics); }
  if (!state.config) {
    root.replaceChildren(h("span.loader", { role: "status", "aria-label": "正在打开" }));
    return; // Boot calls showRoute again once account and config are known.
  }
  if (!names.some(([key]) => key === name)) {
    if (names.length) host.go("circles", names[0][0], { replace: true });
    else host.go("home", "", { replace: true });
    return;
  }
  const title = h("h1", { tabIndex: -1 }, TITLE);
  const goHome = h("button.ib", { onclick: () => host.go("home"), "aria-label": "回到首页", title: "回到首页" }, icon("back"));
  const switcher = h("nav.circle-switch", { "aria-label": TITLE, hidden: names.length < 2 }, names.map(([id, label]) =>
    h("button", { "aria-current": id === name ? "page" : null, onclick: () => {
      if (id !== name) host.go("circles", id, { replace: true });
    } }, label)));
  const panel = h("div.circle-content");
  const body = h("div.pbody.circle-page", {}, h("header.circle-heading", {}, goHome, title, switcher), panel);
  root.setAttribute("aria-label", TITLE);
  root.replaceChildren(body);
  let circle = null, suspended = false;
  function reset() {
    circle?.destroy();
    circle = null;
    panel.replaceChildren();
  }
  function present() {
    if (suspended || root.hidden || location.hash !== hash || !body.isConnected || circle?.current()) return;
    reset();
    if (!circleEnabled(state, name)) {
      const cooling = state.account?.account?.purge_after_ms;
      panel.append(h("section.circle-guest", {}, empty(name === "world" ? "globe" : "heart",
        cooling ? "账号正在注销" : name === "world" ? "登录后和大家聊聊" : "登录后就能看到她们的动态",
        cooling ? "注销期间暂时不能进入。" : name === "world" ? "看看别的玩家在聊什么，也可以发帖。" : "她们会在这里分享日常，你也可以发动态、点赞和评论。",
        h("button.btn.primary", { onclick: () => host.go("page", "account") }, cooling ? "账号与记录" : "去登录"))));
      return;
    }
    const timeline = h("section.circle", { dataset: { circle: name }, "aria-label": name === "heim" ? "海姆圈" : "世界圈" });
    panel.append(timeline);
    circle = mountCircle(host, name, timeline);
  }
  const offAccount = host.on("account-changed", ({ signedIn }) => {
    if (!signedIn || !circle?.current()) reset();
    queueMicrotask(present);
  });
  const offRoute = host.on("route-changed", () => { if (location.hash !== hash) close(); });
  const hide = () => { suspended = true; reset(); };
  const restore = async event => {
    if (!event.persisted) return;
    if (circleAccountReady(state)) {
      try { await host.loadAccount({ verifyOnly: true }); }
      catch { if (body.isConnected) panel.replaceChildren(h("p", {}, "登录状态待确认，请刷新。")); return; }
    }
    suspended = false;
    present();
  };
  window.addEventListener("pagehide", hide);
  window.addEventListener("pageshow", restore);
  function close() {
    offRoute();
    offAccount();
    window.removeEventListener("pagehide", hide);
    window.removeEventListener("pageshow", restore);
    reset();
    body.remove();
    page = null;
  }
  page = { close, current: () => location.hash === hash && body.isConnected && (circle?.current() || !circleAccountReady(state)) };
  if (!state.accountReady) present();
  else void Promise.resolve(state.accountReady).then(present, present);
  if (document.activeElement === initiator || document.activeElement === document.body) title.focus({ preventScroll: true });
}
