// The two spaces share view controls, never an identity, list, request body or cache.
/** What the home module and the page with both spaces are called. */
export const TITLE = "新鲜事";
const uuid = /^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
const worldIds = {
  player: /^wp_[a-f0-9]{12}$/, post: /^wo_[a-f0-9]{32}$/, comment: /^wc_[a-f0-9]{32}$/,
  notification: /^wn_[a-f0-9]{32}$/, case: /^wr_[a-f0-9]{32}$/
};
const common = ["feed", "detail", "post", "comment", "like", "delete", "notifications", "read"];
const allowed = {
  heim: new Set([...common, "generate", "receipt", "favorite"]),
  world: new Set([...common, "rules", "accept", "profile", "blocks", "block", "report", "appeal", "cases"])
};
const number = n => Number.isSafeInteger(n) && n >= 0;
const valid = (pattern, value) => typeof value === "string" && pattern.test(value);
const player = user => valid(worldIds.player, user?.player_id) && typeof user.nickname === "string" && !!user.nickname &&
  !("character_id" in user);
const actor = id => valid(/^[a-f0-9]{12}$/, id);
const actors = ids => Array.isArray(ids) && ids.every(actor) && new Set(ids).size === ids.length;
const check = ok => { if (!ok) throw Error("invalid_response"); };

export const heimKey = "project-snow-public:heim-pending:1";
export function pendingHeimId(host) {
  const value = host.localPreferences.getItem(heimKey);
  return valid(uuid, value) ? value : "";
}

export function circleAccountReady(state) {
  return state.account?.signed_in === true && !!state.account.session_id &&
    !state.account.account?.purge_after_ms && !state.changingAccount;
}

export function circleEnabled(state, name) {
  return (name === "heim" || name === "world") && state.config?.[name + "_circle"]?.enabled === true &&
    circleAccountReady(state);
}

// Reject a misplaced page or receipt in its entirety before it reaches the DOM.
export function checkCircle(name, path, request, data) {
  const world = name === "world";
  const id = (kind, value) => valid(world ? worldIds[kind] : uuid, value);
  const entry = item => {
    check(typeof item?.text === "string" && number(item.created_ms) && number(item.like_count) && typeof item.liked === "boolean");
    if (world) check(player(item.author) && typeof item.mine === "boolean" && !("character_id" in item) && !("liked_by" in item));
    else check((item.author === "player" && item.character_id === "" ||
      item.author === "character" && actor(item.character_id))
      && actors(item.liked_by) && item.liked_by.length + Number(item.liked) === item.like_count && !("player_id" in item));
  };
  const post = (item, detail) => {
    entry(item);
    check(id("post", item.post_id) && number(item.comment_count));
    if (item.expires_ms !== undefined) {
      check(number(item.expires_ms) && item.expires_ms >= item.created_ms ||
        !world && item.favorite === true && item.expires_ms === null);
    }
    if (!world && item.favorite !== undefined)
      check(typeof item.favorite === "boolean" && (!item.favorite || item.author === "character"));
    if ("legacy" in item)
      check(!world && item.legacy === true && item.author === "character" && item.favorite === false);
    if (item.legacy && path === "feed")
      check(data.legacy_until_ms === null ? item.expires_ms === undefined :
        number(data.legacy_until_ms) && item.expires_ms >= data.legacy_until_ms);
    if (request.favorites_only) check(!world && item.favorite === true);
    if (request.legacy_only) check(!world && item.legacy === true);
    if (world) {
      check(!("favorite" in item));
      check(item.title == null || typeof item.title === "string");
      check(item.summary == null || typeof item.summary === "string");
      check(!("recent_comments" in item));
    }
    if (!detail && !("recent_comments" in item)) return;
    const comments = detail ? item.comments : item.recent_comments;
    check(Array.isArray(comments) && (detail || comments.length <= 3) &&
      (!request.post_id || request.post_id === item.post_id));
    const seen = new Set();
    for (const comment of comments) {
      entry(comment);
      check(id("comment", comment.comment_id) && !seen.has(comment.comment_id) &&
        (comment.reply_to == null || (detail ? seen.has(comment.reply_to) : id("comment", comment.reply_to))));
      if (world && comment.floor != null) check(comment.floor === seen.size + 1);
      seen.add(comment.comment_id);
    }
  };
  check(allowed[name]?.has(path) && number(data?.unread) && (data.server_ms == null || number(data.server_ms)));
  if ("legacy_until_ms" in data)
    check(!world && path === "feed" && (data.legacy_until_ms === null || number(data.legacy_until_ms)));
  if (request.legacy_only) check(!world && path === "feed" && !request.favorites_only);
  if ("read_only" in data) check(world && typeof data.read_only === "boolean");
  if (world) {
    check(data.me === null || player(data.me));
    if (path === "rules" || path === "accept" || data.rules != null) {
      const r = data.rules;
      check(typeof r?.version === "string" && !!r.version && typeof r.text === "string" && !!r.text &&
        typeof r.accepted === "boolean" && typeof r.filter_ready === "boolean");
      if (path === "accept") check(r.accepted && r.version === request.version);
      if (data.mute != null) check(id("case", data.mute.case_id) && typeof data.mute.reason === "string" &&
        (data.mute.until_ms === null || number(data.mute.until_ms)) && typeof data.mute.can_appeal === "boolean");
    }
  } else check(!("me" in data) && !("rules" in data) && !("mute" in data));
  if (["feed", "notifications", "blocks", "cases"].includes(path)) {
    check(Array.isArray(data.items) && (data.next_before === null || number(data.next_before) && data.next_before > 0));
    for (const row of data.items) {
      if (path === "feed") post(row, false);
      if (path === "notifications" && "legacy" in row) check(!world && row.legacy === true);
      if (path === "blocks") check(player(row));
      if (path === "notifications") check(id("notification", row?.notification_id) && id("post", row.post_id)
        && (row.comment_id == null || id("comment", row.comment_id)) && number(row.created_ms) && typeof row.read === "boolean"
        && (world ? player(row.actor) && !("character_id" in row) && !("liked_by" in row) && row.kind !== "post"
          : actor(row.character_id) && !("actor" in row) && !("player_id" in row) &&
            (row.liked_by == null || row.kind === "like" && actors(row.liked_by) && row.liked_by.includes(row.character_id))) && ["post", "like", "reply", "comment"].includes(row.kind));
      if (path === "cases") check(id("case", row?.case_id) && id("post", row.post_id) &&
        (row.comment_id == null || id("comment", row.comment_id)) && number(row.created_ms) &&
        ["author", "reporter"].includes(row.role) && ["pending", "dismissed", "removed", "appealing", "upheld", "restored"].includes(row.status));
    }
  }
  if (["detail", "post", "comment", "like"].includes(path)) post(data.post, true);
  if (path === "favorite") {
    check(typeof request.favorite === "boolean" && typeof data.deleted === "boolean");
    if (data.deleted) check(!request.favorite && data.post === null);
    else {
      post(data.post, true);
      check(data.post.author === "character" && data.post.favorite === request.favorite);
    }
  }
  if (path === "profile") check(player(data.me));
  if (path === "delete") check(data.deleted === true);
  if (["appeal", "report"].includes(path)) check(id("case", data.case_id));
  if (["generate", "receipt"].includes(path)) {
    check(valid(uuid, request.request_id) && data.request_id === request.request_id &&
      ["completed", "pending", "failed", "uncertain"].includes(data.status));
    if (data.post !== null) post(data.post, true);
  }
  return data;
}

export function circleClient(host, name) {
  if (!circleEnabled(host.state, name)) throw Error("sign_in_required");
  const session = host.state.account.session_id;
  const controller = new AbortController();
  const current = () => !controller.signal.aborted && circleEnabled(host.state, name) &&
    session === host.state.account.session_id;
  const ensure = () => { if (!current()) throw Error("record_session_changed"); };
  const request = async (path, payload = {}) => {
    ensure();
    check(allowed[name].has(path));
    const data = await host.v2("/" + name + "/" + path, {
      method: "POST", signal: controller.signal, cache: "no-store", redirect: "error",
      headers: { "X-Snow-Record-Session": session }, body: JSON.stringify(payload),
      timeoutMs: path === "generate" ? 165000 : 20000
    });
    ensure();
    return checkCircle(name, path, payload, data);
  };
  // Never repeat paid generation on navigation. The only locally persisted
  // value is a private UUID. Reading it does not require a line credential.
  const pending = () => name === "heim" && current() ? pendingHeimId(host) : "";
  function remember(value) {
    ensure();
    check(name === "heim" && valid(uuid, value));
    if (pending()) throw Error("heim_unresolved");
    host.localPreferences.setItem(heimKey, value);
    if (pending() !== value) throw Error("heim_storage");
  }
  function forget(value) {
    if (value && pending() === value) host.localPreferences.removeItem(heimKey);
  }
  return { current, request, pending, remember, forget, destroy: () => controller.abort() };
}

export function circleNames(state) {
  return [["heim", "海姆圈"], ["world", "世界圈"]].filter(([name]) => state.config?.[name + "_circle"]?.enabled === true);
}

/** 刚刚, 14 分钟前, 3 小时前, 昨天 22:11, 12月26日 22:11. The two clocks can differ by a minute or so. */
export function agoText(ms, now) {
  const minutes = Math.floor((now - ms) / 60000);
  if (minutes < 1) return "刚刚";
  if (minutes < 60) return minutes + " 分钟前";
  const at = new Date(ms), today = new Date(now), pad = n => String(n).padStart(2, "0");
  const time = pad(at.getHours()) + ":" + pad(at.getMinutes());
  if (at.toDateString() === today.toDateString()) return Math.floor(minutes / 60) + " 小时前";
  today.setDate(today.getDate() - 1);
  if (at.toDateString() === today.toDateString()) return "昨天 " + time;
  return at.getMonth() + 1 + "月" + at.getDate() + "日 " + time;
}

// Preferences are scoped to this account space. Store only seen identifiers, never authors or prose.
const seenKey = name => "project-snow-public:circle-seen:1:" + name;
export function noteSeen(host, name, items) {
  if (circleEnabled(host.state, name)) host.localPreferences.setItem(seenKey(name), items.slice(0, 12).map(p => p.post_id).join(","));
}
export function hasNewPosts(host, name, items) {
  const seen = new Set((host.localPreferences.getItem(seenKey(name)) || "").split(","));
  return items.some(p => (name === "heim" ? p.author === "character" : !p.mine) && !seen.has(p.post_id));
}

// Dates are stamped by the service. Only elapsed time is taken from the device.
// Cached views can outlive the next deadline, including after a mobile sleep.
export const DAY_MS = 86400000;
export function expiresAt(item, timeline = false) {
  const end = item.expires_ms ?? Infinity;
  if (timeline && (item.favorite === true || item.legacy === true))
    return Math.min(end, item.created_ms + 30 * DAY_MS);
  return end;
}
export function circleClock() {
  let reference = 0;
  return {
    sync(data) {
      if (number(data.server_ms)) reference = data.server_ms - Date.now();
    },
    now: () => Date.now() + reference,
    next(items, timeline, action) {
      let end = Infinity;
      for (const item of items) end = Math.min(end, expiresAt(item, timeline));
      if (!Number.isFinite(end)) return;
      return setTimeout(action, Math.max(1, Math.min(2147483647, end - Date.now() - reference + 1)));
    }
  };
}
