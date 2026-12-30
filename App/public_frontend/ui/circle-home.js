// 首页的「新鲜事」：海姆圈和世界圈各露出最近几条。首屏画完才装入，内容只留在当前页面上。
import { h, icon, loadOptionalModule, loadStyles } from "/ui/dom.js";
import { face, ownFace } from "/ui/parts.js";
import { agoText, circleAccountReady, circleClient, circleClock, circleNames, expiresAt, hasNewPosts, TITLE } from "/modules/circles.mjs";

const idle = callback => window.requestIdleCallback
  ? window.requestIdleCallback(callback, { timeout: 2000 }) : window.setTimeout(callback, 100);
const visible = () => !document.hidden && !document.getElementById("home-surface").hidden;
// A tall window has room beside her for a few more.
const rows = () => innerWidth < 1100 ? 3 : Math.min(5, Math.max(3, Math.floor((innerHeight - 664) / 122)));
const about = {
  heim: { mark: "heart", note: "她们自己发的日常", empty: "还没有动态，去发第一条吧" },
  world: { mark: "globe", note: "玩家们在聊什么", empty: "还没有帖子，来开个头吧" }
};

function firstLine(text, limit) {
  const line = Array.from(text.split(/\r?\n/, 1)[0]);
  return line.slice(0, limit).join("") + (line.length > limit ? "…" : "");
}

function excerpt(host, name, post, now) {
  const at = h("time", { dateTime: new Date(post.created_ms).toISOString() }, agoText(post.created_ms, now));
  if (name === "world") return h("span.circle-excerpt", {},
    h("b", { dir: "auto" }, firstLine(post.title || post.text, 40)),
    h("small", {}, h("bdi", {}, post.author.nickname), " · ", at),
    h("span.circle-replies", {}, icon("msg"), h("span.sr-only", {}, "回复 "), post.comment_count));
  const person = post.character_id && host.characterById(post.character_id);
  return h("span.circle-excerpt", {}, person ? face(host, person, { className: "s" }) : ownFace(host),
    h("small", {}, h("bdi", {}, person ? person.display_name : post.character_id ? "少女" : "我"),
      post.character_id && h("i.circle-ai", {}, "AI 生成"), at),
    h("span", { dir: "auto" }, firstLine(post.text, 60)));
}

export async function startCircles(host) {
  // Without its styles the list would stand there as loose text for a moment. If they are missing it still opens both circles.
  await loadStyles("/ui/circles.css").catch(() => {});
  if (host.circleHome) return;
  const { state } = host;
  const section = host.circleHome = h("section.circle-home", { "aria-label": TITLE });
  const clients = new Map(), expirations = new Map();
  let epoch = 0, session = "", timer;
  function clear() {
    ++epoch;
    clearTimeout(timer);
    for (const api of clients.values()) api.destroy();
    clients.clear();
    for (const handle of expirations.values()) clearTimeout(handle);
    expirations.clear();
    section.replaceChildren();
    session = "";
  }
  function paint() {
    clear();
    const token = epoch;
    const ready = circleAccountReady(state);
    session = ready ? state.account.session_id : "";
    const names = circleNames(state);
    section.hidden = !names.length;
    section.append(h("header", {}, h("h2", {}, TITLE)));
    for (const [name, label] of names) {
      const { mark, note, empty } = about[name];
      const status = h("span.circle-summary-status", {}, ready ? "" : "登录后查看");
      const lines = h("span.circle-excerpts", {}, h("span.circle-summary-note", {}, ready ? "正在读取…" : note));
      const button = h("button.circle-summary", { dataset: { circle: name },
        onclick: () => host.go("circles", name) }, h("b", {}, icon(mark), label), status, icon("chev"), lines);
      section.append(button);
      if (!ready) continue;
      idle(async () => {
        if (epoch !== token || !visible() || !circleAccountReady(state) || session !== state.account.session_id) return;
        const api = circleClient(host, name);
        clients.set(name, api);
        try {
          const room = rows();
          const result = await api.request("feed", { limit: room });
          const { items, unread } = result;
          if (epoch !== token || !api.current() || !visible()) return;
          const clock = circleClock();
          clock.sync(result);
          const recent = items.filter(item => expiresAt(item, true) > clock.now()).slice(0, room);
          expirations.set(name, clock.next(recent, true, refresh));
          const fresh = hasNewPosts(host, name, recent);
          button.dataset.new = String(fresh || unread > 0);
          status.textContent = unread ? unread + " 条新互动" : fresh ? name === "heim" ? "有新动态" : "有新帖子" : "";
          lines.replaceChildren(...(recent.length ? recent.map(post => excerpt(host, name, post, clock.now()))
            : [h("span.circle-summary-note", {}, empty)]));
          host.bindAvatarImages(lines);
        } catch {
          if (api.current() && epoch === token) lines.firstChild.textContent = "摘要暂时不可用，点此进入";
        } finally {
          api.destroy();
          if (clients.get(name) === api) clients.delete(name);
        }
      });
    }
  }
  function refresh() {
    if (visible()) paint();
    else clear();
  }
  host.on("route-changed", ({ view }) => view === "home" ? paint() : clear());
  host.on("account-changed", ({ signedIn }) => {
    if (!signedIn) clear(); // The sign-out event can precede clearing state.account.
    else if (!circleAccountReady(state) || session !== state.account.session_id) refresh();
    if (!signedIn) queueMicrotask(() => { if (!state.account?.signed_in) refresh(); });
  });
  host.on("circle-updated", ({ name }) => {
    if (name !== "heim" || !visible()) return;
    clearTimeout(timer);
    timer = setTimeout(refresh, 500);
  });
  window.addEventListener("pagehide", clear);
  window.addEventListener("pageshow", event => { if (event.persisted) refresh(); });
  document.addEventListener("visibilitychange", refresh);
  refresh();
  host.renderHome();
  if (state.config.heim_circle?.auto_enabled) {
    void loadOptionalModule("/ui/heim-auto.js").then(m => m.startAuto(host)).catch(() => {});
  }
}
