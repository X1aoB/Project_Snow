import { h, icon, menu, sheet, toast } from "/ui/dom.js";
import { empty, face, ownFace } from "/ui/parts.js";
import { agoText, circleClient, circleClock, DAY_MS, expiresAt, noteSeen } from "/modules/circles.mjs";
import { mountAuto } from "/ui/heim-auto.js";
import { heimInvitations } from "/ui/heim-invitations.js";
import { reasons, sanctionText, worldForum } from "/ui/world-forum.js";

const explanations = {
  invalid_request: "请检查填写的内容和长度。",
  invalid_response: "没有收到这个圈的有效结果，请重新查看。",
  request_id_conflict: "这次提交已有回执，请刷新确认。",
  world_content_rejected: "请检查昵称或正文，避免联系方式、链接或冒充他人。",
  world_profile_required: "请先设置世界圈的公开昵称。",
  world_case_conflict: "处理进度已更新，请重新查看回执。",
  world_posts_full: "已达到帖子上限，请先清理旧帖子。",
  heim_favorite_unavailable: "只能收藏少女们的动态。",
  heim_posts_full: "已达到动态上限，请先清理旧动态。",
  world_comments_full: "这个帖子的讨论已满。",
  heim_comments_full: "这条动态的讨论已满。",
  heim_generation_busy: "还有一份邀请等待回应，请稍后再看。",
  heim_unresolved: "请先核对上一次邀请的结果。",
  heim_storage: "无法保留查询编号，已停止邀请。请检查本机存储权限。",
  heim_consent_required: "本次邀请需要重新确认。",
  credential_invalid: "请在通讯线路重新接通后再邀请。",
  line_changed: "通讯线路已变化，请重新确认后再邀请。"
};
const decisions = { pending: "等待处理", dismissed: "未下架", removed: "已下架", appealing: "申诉复核中", upheld: "维持下架", restored: "已恢复" };
const tabs = { feed: "动态", favorites: "我的收藏", legacy: "旧动态", notifications: "互动", blocks: "已屏蔽", cases: "处理回执" };
const labels = { post: "发了动态", comment: "评论了你", reply: "回复了你", like: "给你点了赞" };
const when = ms => new Date(ms).toLocaleString("zh-CN", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
const display = user => user.nickname + " · " + user.player_id;
const target = (post, comment) => ({ post_id: post.post_id, ...(comment ? { comment_id: comment.comment_id } : {}) });
const plain = value => h("p.circle-text", { dir: "auto" }, value);
const action = (text, click, symbol, props = {}) => h("button.cact", { onclick: click, ...props }, symbol && icon(symbol), text);
const ref = (post, comment) => ({ post_id: post.post_id, ...(comment ? { reply_to: comment.comment_id } : {}) });
/** What is needed less often stands behind one button. */
function more(items) {
  const button = action(null, () => menu(button, items), "more", { "aria-label": "更多", title: "更多", "aria-haspopup": "menu" });
  return button;
}
/** An untitled thread is listed by its first line. The words of the heading are never repeated below it. */
function listed(post) {
  const heading = post.title || post.text.split(/\r?\n/, 1)[0];
  const rest = post.text.startsWith(heading) ? post.text.slice(heading.length).trim() : post.summary || post.text;
  return [heading, Array.from(rest).slice(0, 120).join("")];
}

export function mountCircle(host, name, root) {
  const api = circleClient(host, name), world = name === "world";
  const dialogs = new Set(), scroller = root.closest(".pbody"), clock = circleClock();
  let expiryTimer, legacyTimer, legacyUntil;
  document.addEventListener("visibilitychange", checkExpiry);
  const current = () => api.current() && root.isConnected;
  let tab = "feed", items = [], detail = null, cursor = null, unread = 0, me = null;
  let busy = false, loaded = false, failed = false, lastScroll = 0, focusComment = null;
  const stamp = ms => h("time", { dateTime: new Date(ms).toISOString(), title: when(ms) }, agoText(ms, clock.now()));
  const controls = h("div.circle-controls"), navigation = h("div.circle-tabs"), own = h("div.circle-own", { hidden: true }),
    live = h("div.circle-status", { role: "status", hidden: true }),
    feed = h("div.circle-feed"), invites = h("div.circle-invites", { hidden: true, role: "status" });
  const rules = h("div.world-policy"), autoPanel = h("section.heim-auto", { hidden: true });
  const forum = world ? worldForum({ open, run, send, warn, current, appeal, panel: rules }) : null;
  if (world) document.addEventListener("visibilitychange", checkMode);
  function checkMode() {
    if (document.hidden || !current() || !loaded || busy || dialogs.size) return;
    void run(async () => {
      const previous = forum.readOnly;
      await send("rules", {});
      if (previous !== forum.readOnly) paint();
    });
  }
  const noun = world ? "帖子" : "动态", tabName = id => world && id === "feed" ? "全部帖子" : tabs[id];
  const scope = world ? "所有登录玩家可见" : "仅你和你的少女们可见";
  const cover = h("header.circle-cover", {}, world ? h("span.circle-seal", {}, icon("globe")) : scenery(),
    h("div.circle-cover-copy", {}, h("strong", { dir: "auto" }, world ? "世界圈" : host.state.account.account?.username || "分析员"), h("small", {}, scope)),
    !world && ownFace(host, "circle-me"), controls);
  const side = h("aside.circle-side", { "aria-label": world ? "我的昵称和发言规则" : "自动互动和保留期限" },
    world ? [own, rules] : autoPanel, h("p.circle-keep", {}, world ? "只和玩家分享，角色不会参与。帖子及回复保留 30 天。" :
      "少女们的动态保留 7 天，收藏后永久保留。自己的动态保留 30 天，可点赞和评论。回复随原帖保留。"));
  root.replaceChildren(cover, side, invites, navigation, live, feed);
  const preDisabled = new WeakSet();
  const paused = new WeakSet();
  // Automation has its own request lock and consent state. Loading the feed
  // must never swallow a tap or enable an unchecked confirmation on completion.
  const releaseAuto = !world && mountAuto({ host, current, open: options => open(options, true), warn, panel: autoPanel, updated(quiet) {
    if (busy || dialogs.size || document.querySelector(".menu") || detail || tab !== "feed" || scroller.scrollTop > 24 || items.length > 12) {
      if (quiet) return;
      live.replaceChildren(action("有新互动，刷新动态", () => run(() => reload("feed"))));
      live.hidden = false;
    } else void run(() => list(false));
  } });

  /** The observation deck at this hour. Without the pictures the sky behind it stays. */
  function scenery() {
    const art = host.state.config.scene_art, period = host.currentPeriod();
    return art?.places?.observation?.periods?.includes(period) &&
      h("img.circle-place", { src: art.base + "/observation/" + period + ".webp", alt: "", decoding: "async" });
  }
  function destroy() {
    clearTimeout(expiryTimer);
    clearTimeout(legacyTimer);
    document.removeEventListener("visibilitychange", checkExpiry);
    document.removeEventListener("visibilitychange", checkMode);
    if (releaseAuto) releaseAuto();
    const opened = root.querySelector('[aria-haspopup][aria-expanded="true"]');
    if (opened) menu(opened);
    api.destroy();
    for (const item of dialogs) {
      const message = item.dialog.querySelector("#toast");
      if (message) document.body.append(message);
      item.close();
      item.dialog.remove();
    }
    dialogs.clear();
    items = [];
    me = detail = null;
    root.replaceChildren();
  }
  function open(options, independent = false) {
    if (!current() || (busy && !independent)) return;
    const box = sheet({ ...options, className: "circle-sheet", onclose() {
      dialogs.delete(box);
      options.onclose?.();
    } });
    box.independent = independent;
    dialogs.add(box);
    return box;
  }
  function warn(message) {
    if (!current()) return;
    const box = [...dialogs].reverse().find(item => item.dialog.open);
    if (!box) { live.textContent = message; live.hidden = false; return; }
    const alert = box.body.querySelector(".circle-warning") || h("p.circle-warning", { role: "alert" });
    alert.textContent = message;
    box.body.append(alert);
    alert.scrollIntoView({ block: "nearest" });
  }
  function syncActions() {
    // While opening a discussion the old inline reply buttons remain on
    // screen. Keep them visibly inactive until the selected view is ready.
    for (const section of [controls, own, navigation, feed]) {
      for (const button of section.querySelectorAll("button")) {
        if (busy && !button.disabled) {
          paused.add(button);
          button.disabled = true;
        } else if (!busy && paused.delete(button)) button.disabled = false;
      }
    }
  }
  function locking(next) {
    busy = next;
    root.setAttribute("aria-busy", String(next));
    syncActions();
    for (const box of dialogs) {
      if (box.independent) continue;
      box.dialog.querySelectorAll("button,input,textarea,select").forEach(el => {
        if (next && el.disabled) preDisabled.add(el);
        el.disabled = next || preDisabled.has(el);
        if (!next) preDisabled.delete(el);
      });
    }
  }
  async function run(task) {
    if (!current() || busy) return;
    live.hidden = true;
    locking(true);
    try { await task(); }
    catch (error) {
      if (!current()) return;
      if (error.httpStatus === 401 || error.message === "record_session_changed") {
        destroy();
        host.go("page", "account", { replace: true });
        void host.loadAccount().catch(() => {});
        return;
      }
      if (!loaded) { failed = true; paint(); }
      if (forum && ["world_rules_required", "world_muted", "world_filter_unavailable", "world_read_only"].includes(error.message)) {
        if (error.message === "world_read_only") forum.receive({ read_only: true });
        try { await send("rules", {}); } catch { /* Keep drafts and the original error. */ }
        if (error.message === "world_read_only") paint();
      }
      const message = forum?.rejection(error);
      if (message) { warn(message); return; }
      warn(explanations[error.message] || (error.httpStatus === 404 ? "内容已不可见，请刷新。"
        : error.httpStatus === 429 ? "操作次数较多，请稍后再试。"
        : "还没有确认结果，请检查网络。原样再次提交不会重复发帖。"));
    } finally { if (current()) locking(false); }
  }
  async function send(path, payload) {
    const result = await api.request(path, payload);
    if (!current()) throw Error("record_session_changed");
    clock.sync(result);
    unread = result.unread;
    if (world) {
      me = result.me;
      const previous = forum.readOnly;
      forum.receive(result);
      if (previous !== forum.readOnly && !result.rules && path !== "rules") await send("rules", {});
    }
    return result;
  }
  function confirm(title, note, label, submit, danger = false) {
    const box = open({ title, note, foot: [
      h("button.btn", { onclick: () => box.close(), autofocus: true }, "取消"),
      h(danger ? "button.btn.danger" : "button.btn.primary", { onclick: () => run(() => submit(box)) }, label)
    ] });
    return box;
  }
  function form({ title, note, value = "", label, limit = 400, submit, choice, hint = title, optional = false, publicInput = false, withTitle = false }) {
    const field = h(limit === 20 ? "input" : "textarea", { value, rows: limit > 400 ? 6 : 4, autofocus: true,
      "aria-label": title, placeholder: optional ? "补充说明（选填）" : hint, autoComplete: "off" });
    const heading = withTitle ? h("input.world-title", { placeholder: "标题（选填，最多 80 字）", "aria-label": "帖子标题", autoComplete: "off" }) : null;
    const count = h("small.circle-count");
    const update = () => {
      const n = [...field.value.trim()].length;
      count.textContent = n + " / " + limit;
      count.classList.toggle("error", n > limit);
    };
    update();
    field.oninput = update;
    let previous, id;
    const box = open({ title, note, body: [choice, heading, heading && forum.guidance(), field, count,
      publicInput && forum.guidance()], foot: [
      h("button.btn", { onclick: () => box.close() }, "取消"),
      h("button.btn.primary", { onclick: () => run(async () => {
        const text = field.value.trim();
        if (!optional && !text || [...text].length > limit) { warn("请检查填写内容的长度。"); return; }
        const headingText = heading?.value.trim() || "";
        if ([...headingText].length > 80) { warn("标题最多 80 字。"); return; }
        const signature = JSON.stringify([headingText, text]);
        if (signature !== previous) { id = host.newId(); previous = signature; }
        await submit(text, id, box, headingText);
      }) }, label)
    ] });
  }
  function profile() {
    if (!world || !current() || busy) return;
    forum.guard(() => form({ title: "世界圈公开昵称", publicInput: true, note: me ? "改名后，以前发的内容也会显示新昵称。公开编号不变。" :
      "请为世界圈取一个昵称。它将和你的公开编号一起显示，请勿填写真实姓名或联系方式。",
      label: "保存公开昵称", hint: "最多 20 个字", value: me?.nickname, limit: 20, async submit(nickname, id, box) {
        await send("profile", { nickname });
        box.close();
        await reload();
      } }));
  }
  const withProfile = click => () => { if (world && !me) profile(); else if (!busy && current()) click(); };
  const invite = world ? null : heimInvitations({ host, api, current, open, confirm, run, send, panel: invites,
    onPost: post => editPost(post, true), warn });
  function publish(comment, parent = detail) {
    const post = parent;
    const targetName = comment ? "回复 " + author(comment) : "写评论";
    const begin = () => form({ title: post ? targetName : world ? "写帖子" : "写动态",
      note: scope + (world ? " · " + display(me) : host.state.config.heim_circle.auto_enabled
        ? " · 若已开启自动互动，少女们可能稍后回复并使用你的线路。" : " · 不会自动邀请少女们"),
      publicInput: world, withTitle: world && !post,
      hint: comment ? "写下你的回复" : post ? "写下你的评论" : world ? "想和大家聊点什么？" : "今天有什么想说的？",
      label: post ? (comment ? "发送回复" : "发送评论") : world ? "发布到世界圈" : "发布到海姆圈", limit: post ? 400 : 1000,
      async submit(text, request_id, box, title) {
        const result = await send(post ? "comment" : "post", { request_id, text, ...(title ? { title } : {}),
          ...(post ? ref(post, comment) : {}) });
        box.close();
        editPost(result.post, true);
        if (post) reveal(result.post.comments[result.post.comments.length - 1]?.comment_id);
        if (!world) host.emit("heim-player-spoke", {});
      } });
    if (world) forum.guard(begin);
    else begin();
  }
  function editPost(post, added = false) {
    if (!current()) return;
    if (detail?.post_id === post.post_id) detail = post;
    const index = items.findIndex(item => item.post_id === post.post_id);
    if (tab === "feed" || tab === "favorites" && post.favorite || tab === "legacy" && post.legacy) {
      if (index >= 0) items[index] = post;
      else if (added) { items.unshift(post); if (!detail) scroller.scrollTop = 0; }
    }
    paint();
  }
  function favorite(post) {
    const removing = post.favorite === true;
    const change = async box => {
      const result = await send("favorite", { post_id: post.post_id, favorite: !removing });
      box?.close();
      if (result.deleted || removing && tab === "favorites" || !removing && tab === "legacy") {
        detail = null;
        items = items.filter(item => item.post_id !== post.post_id);
        paint();
        if (result.deleted) warn("这条动态已满 7 天，取消收藏后已删除。");
        else if (tab === "legacy") {
          toast("已保存到「我的收藏」。");
          if (!items.length && cursor) await listMore();
        }
      } else editPost(result.post);
    };
    if (removing) {
      const expired = post.created_ms + 7 * DAY_MS <= clock.now();
      const note = expired ? "这条动态已满 7 天，取消收藏会立即删除动态、回复和点赞，无法撤销。" :
        "取消后恢复原保留期限。若确认时已满 7 天，动态、回复和点赞会立即删除，无法撤销。";
      confirm("取消收藏？", note, "确认取消收藏", change, expired);
    } else void run(change);
  }
  function remove(post, comment) {
    confirm(comment ? "删除这条评论？" : world ? "删除这个帖子？" : "删除这条动态？", "下方的回复、点赞和相关通知也会删除，无法撤销。", "删除", async box => {
      await send("delete", target(post, comment));
      box.close();
      if (!comment) {
        detail = null;
        items = items.filter(item => item.post_id !== post.post_id);
        paint();
      } else {
        // The old replies leave at once, also when the next look fails.
        Object.assign(post, { comments: [], recent_comments: [], comment_count: 0 });
        paint();
        editPost((await send("detail", { post_id: post.post_id })).post);
      }
      if (tab !== "feed") await list(false);
    }, true);
  }
  function report(post, comment) {
    const choice = h("select", { "aria-label": "举报原因" }, Object.entries(reasons).map(([value, text]) => h("option", { value }, text)));
    form({ title: "举报" + (comment ? "评论" : noun), note: host.state.config.world_circle?.direct_publish
      ? "仅站长可查看举报，不会公开举报人，也不会自动隐藏内容。" : "仅供审核人员处理，不会公开举报人。", choice, optional: true,
      label: "提交举报", async submit(text, id, box) {
        await send("report", { ...target(post, comment), reason: choice.value, ...(text ? { text } : {}) });
        box.close();
        toast("举报已提交，可在「处理回执」查看。");
      } });
  }
  function block(user, blocked) {
    confirm(blocked ? "屏蔽这位玩家？" : "解除屏蔽？", display(user) + (blocked ? "。双方将看不到彼此的帖子、评论和相关互动。" : "。双方可再次看到彼此仍然保留的内容。"),
      blocked ? "屏蔽" : "解除屏蔽", async box => {
        await send("block", { player_id: user.player_id, blocked });
        box.close();
        await reload(blocked ? "feed" : "blocks");
      }, blocked);
  }
  function appeal(item) {
    form({ title: "填写申诉说明", note: "请简要说明需要复核的原因。", label: "提交申诉", async submit(text, id, box) {
      await send("appeal", { case_id: item.case_id, text });
      box.close();
      await send("rules", {});
      await reload("cases");
    } });
  }
  function role(id) { return host.characterById(id)?.display_name || "少女"; }
  const symbol = user => h("span.circle-symbol", { "aria-hidden": "true", dataset: { tint: user ? parseInt(user.player_id.slice(-1), 16) % 6 : 0 } },
    user ? Array.from(user.nickname)[0] : icon("user"));
  const picture = (id, user) => {
    const character = id && host.characterById(id);
    return character ? face(host, character, { className: "s" }) : world || id ? symbol(user) : ownFace(host);
  };
  function author(item) { return world ? display(item.author) : item.character_id ? role(item.character_id) : "我"; }
  /** `floor` and `starter` belong to a reply in the forum: where it stands, and whether the thread is theirs. */
  function identity(item, floor, starter) {
    const user = world && item.author;
    return h("header.byline", {}, picture(item.character_id, user),
      h("div", {}, h("b", { dir: "auto" }, world ? user.nickname : author(item)),
        world && item.mine && h("span.circle-owner", {}, "我"), starter && h("span.circle-owner", {}, "楼主"),
        world ? h("span.circle-id", { title: user.player_id }, detail ? user.player_id : "#" + user.player_id.slice(-6))
          : item.character_id && h("span.circle-ai", {}, "AI 生成"),
        stamp(item.created_ms)),
      floor && h("span.world-floor", {}, floor + " 楼"));
  }
  const like = (post, comment) => withProfile(() => run(async () => {
    const result = await send("like", { ...target(post, comment), liked: !(comment || post).liked });
    editPost(result.post);
  }));
  function likes(post, comment) {
    const { liked, like_count } = comment || post, name = liked ? "已赞" : "点赞";
    return action(like_count || null, like(post, comment), "heart",
      { disabled: forum?.readOnly, "aria-label": name + (like_count ? " " + like_count : ""),
        "aria-pressed": String(liked), title: forum?.readOnly ? "暂时只读" : liked ? "取消点赞" : name });
  }
  const others = (post, comment) => more([
    !world && { label: "邀请回应", icon: "plus", run: () => invite.pick(ref(post, comment)) }, null,
    ...(!world || (comment || post).mine ? [{ label: "删除", icon: "trash", danger: true, run: () => remove(post, comment) }] :
      [{ label: "举报", icon: "bell", run: withProfile(() => report(post, comment)) },
        { label: "屏蔽", icon: "hide", run: withProfile(() => block((comment || post).author, true)) }])]);
  const theirs = item => item.character_id ? { snowCharacter: item.character_id } : {};
  function card(post) {
    const read = () => run(() => show(post.post_id)), write = withProfile(() => publish(null, post));
    const [subject, summary] = world && !detail ? listed(post) : [post.title, post.text];
    return h("article.circle-post", { dataset: theirs(post) },
      identity(post),
      subject && h("h2.world-subject", { dir: "auto" }, detail ? subject : h("button", { onclick: read }, subject)),
      summary && plain(summary),
      post.favorite && h("small.circle-saved", {}, icon("star"), "已收藏 · 永久保留"),
      post.legacy && h("small.circle-legacy", {}, post.expires_ms == null ?
        "旧动态 · 收藏期限尚未开始" : "旧动态 · 请在 " + when(post.expires_ms) + " 前收藏"),
      h("footer.circle-actions", {}, likes(post),
        world && !detail ? action(post.comment_count, read, "msg", { "aria-label": "评论 " + post.comment_count, title: "看评论" })
          : !detail && action(null, write, "msg", { "aria-label": "写评论", title: "写评论" }),
        !world && post.character_id && typeof post.favorite === "boolean" &&
          action(null, () => favorite(post), "star", { className: "cact circle-favorite", "aria-pressed": String(post.favorite),
            "aria-label": post.favorite ? "取消收藏" : "收藏", title: post.favorite ? "取消收藏" : "收藏" }),
        others(post)),
      !world && below(post, read));
  }
  /** Who liked it and the last comments, in one block below the post. */
  function below(post, read) {
    const liked = [...(post.liked ? ["我"] : []), ...post.liked_by.map(role)];
    const recent = !detail && (post.comments?.slice(-3) || post.recent_comments) || [];
    if (!liked.length && !recent.length) return null;
    const names = new Map(recent.map(c => [c.comment_id, author(c)]));
    return h("div.circle-below", {}, liked.length > 0 && h("p.circle-likes", {}, icon("heart"), h("span.sr-only", {}, "点赞的人："), liked.join("、")),
      recent.length > 0 && h("section.circle-recent", { "aria-label": "最近评论" }, recent.map(c =>
        h("article.circle-comment", { dataset: { comment: c.comment_id, ...theirs(c) } },
          h("button.circle-say", { title: "回复", onclick: () => { if (!busy && current()) publish(c, post); } }, h("b", {}, author(c)),
            c.character_id && h("span.circle-ai", {}, "AI 生成"), names.has(c.reply_to) && [" 回复 ", names.get(c.reply_to)], "：",
            h("span.circle-text", { dir: "auto" }, c.text)),
          likes(post, c), others(post, c)))),
      post.comment_count > recent.length && !detail && action("查看全部 " + post.comment_count + " 条评论", read));
  }
  function answer(post, comment, names, floor) {
    const quoted = names.get(comment.reply_to);
    return h("article.circle-comment", { dataset: { comment: comment.comment_id, ...theirs(comment) } },
      identity(comment, world && (comment.floor || floor), world && comment.author.player_id === post.author.player_id),
      comment.reply_to && h("p.circle-reply", { dir: "auto" }, "回复 ", quoted ? [world && quoted.floor && quoted.floor + " 楼 ",
        h("b", {}, world ? quoted.author.nickname : author(quoted)), "：", quoted.text] : "上条评论"),
      plain(comment.text),
      h("footer.circle-actions", {}, likes(post, comment), !forum?.readOnly &&
        action("回复", withProfile(() => publish(comment, post)), "msg"), others(post, comment)));
  }

  function reveal(id) {
    const row = [...feed.querySelectorAll("[data-comment]")].find(el => el.dataset.comment === id);
    if (row) {
      row.classList.add("highlight");
      row.scrollIntoView({ block: "nearest" });
    }
  }
  function notice(item) {
    const name = world ? item.actor.nickname : item.liked_by?.length ? item.liked_by.map(role).join("、") : role(item.character_id);
    return h("button.circle-notice", { dataset: { read: String(item.read) }, onclick: () => run(async () => {
      if (!item.read) {
        await send("read", { notification_ids: [item.notification_id] });
        item.read = true;
        paint();
      }
      await show(item.post_id, item.comment_id);
    }) }, picture(item.liked_by?.[0] || item.character_id, item.actor),
      h("span", {}, h("b", { dir: "auto" }, name), world && h("span.circle-id", {}, item.actor.player_id), " ", labels[item.kind], stamp(item.created_ms)),
      !item.read && h("span.circle-dot", { role: "img", "aria-label": "未读" }), icon("chev"));
  }
  function receipt(item) {
    return h("article.circle-case", {}, h("strong", {}, item.role === "reporter" ? "我的举报" : "我的内容", " · ", decisions[item.status]),
      stamp(item.created_ms), h("p", {}, (item.comment_id ? "评论" : noun) + " · " + reasons[item.reason]),
      item.role === "author" && h("p.world-decision", {}, sanctionText(item)),
      h("small", {}, item.case_id), item.can_appeal && action("申诉", () => appeal(item)));
  }
  function syncLegacy(result) {
    clearTimeout(legacyTimer);
    legacyUntil = result.legacy_until_ms;
    if (legacyUntil === null) {
      legacyTimer = setTimeout(checkCutover, 15 * 60 * 1000);
      return;
    }
    // A page may have been opened before the one-time cutover. Apply the
    // server's first real deadline to all pending cards, including notices.
    for (const row of detail ? [...items, detail] : items) {
      if (row.legacy && row.expires_ms == null) row.expires_ms = legacyUntil ?? 0;
    }
  }
  async function checkCutover() {
    if (!current() || document.hidden || legacyUntil !== null) return;
    clearTimeout(legacyTimer);
    legacyTimer = setTimeout(checkCutover, 15 * 60 * 1000);
    if (!loaded || busy) return;
    const result = await api.request("feed", { limit: 1 }).catch(() => null);
    if (result && current() && !busy && legacyUntil === null && result.legacy_until_ms !== null) {
      clock.sync(result);
      syncLegacy(result);
      paint();
    }
  }
  function checkExpiry(event) {
    if (!current() || !loaded) return;
    if (event?.type === "visibilitychange") void checkCutover();
    const now = clock.now();
    const expired = detail && expiresAt(detail) <= now;
    const missing = items.some(item => expiresAt(item, tab === "feed") <= now);
    const ended = legacyUntil != null && legacyUntil <= now;
    if (ended) legacyUntil = undefined;
    if (expired || missing || ended) {
      paint();
      if (expired) warn("原帖已到保留期限，不能继续互动。");
      if (!busy && !detail && !dialogs.size && !document.hidden) void run(() => list(false));
    } else scheduleExpiry();
  }
  function scheduleExpiry() {
    clearTimeout(expiryTimer);
    const shown = detail ? [detail] : items;
    const deadlines = legacyUntil == null ? shown : [...shown, { expires_ms: legacyUntil }];
    expiryTimer = clock.next(deadlines, !detail && tab === "feed", checkExpiry);
  }
  function paint() {
    if (!current()) return;
    const now = clock.now();
    items = items.filter(item => expiresAt(item, tab === "feed") > now);
    if (detail && expiresAt(detail) <= now) detail = null;
    scheduleExpiry();
    root.dataset.view = detail ? "detail" : "list";
    controls.replaceChildren(...[
      forum?.readOnly ? h("span.world-paused", {}, icon("shield"), "暂时只读")
        : world && !me ? h("button.btn.primary", { onclick: profile }, icon("id"), "设置公开昵称")
        : h("button.btn.primary", { onclick: withProfile(() => publish()) }, icon("pen"), world ? "写帖子" : "写动态"),
      !world && h("button.btn", { onclick: () => invite.pick({}) }, icon("plus"), "邀请少女们")
    ].filter(Boolean));
    controls.style.visibility = loaded ? "" : "hidden";
    own.hidden = !me;
    if (me) own.replaceChildren(h("small", {}, "我在世界圈"),
      h("button.circle-profile", { onclick: profile, disabled: forum.readOnly, title: forum.readOnly ? "暂时只读" : "修改公开昵称" },
        h("span", {}, h("b", { dir: "auto" }, me.nickname), h("span.circle-id", {}, me.player_id)), !forum.readOnly && icon("edit")));
    const transition = !world && (legacyUntil === null || legacyUntil > now);
    const sections = world ? ["feed", "notifications", "blocks", "cases"] :
      transition ? ["feed", "favorites", "legacy", "notifications"] : ["feed", "favorites", "notifications"];
    navigation.replaceChildren(...(detail ? [action("回到" + tabName(tab), () => {
      if (busy) return;
      detail = null;
      paint();
      scroller.scrollTop = lastScroll;
    }, "back")] : sections.map(id =>
      action(tabName(id) + (id === "notifications" && unread ? " " + unread : ""), () => run(() => reload(id)), null, { "aria-pressed": String(id === tab) }))),
      loaded && action("刷新", () => run(() => detail ? show(detail.post_id, focusComment) : reload(tab)), null, { className: "cact circle-refresh" }) || "");
    if (!loaded) {
      feed.replaceChildren(failed ? h("button.btn", { onclick: () => run(() => reload(tab)) }, "重新加载") :
        h("span.loader", { role: "status", "aria-label": "正在读取" }));
      if (busy) syncActions();
      return;
    }
    if (detail) {
      const names = new Map(detail.comments.map(c => [c.comment_id, c]));
      feed.replaceChildren(card(detail), h("h2.circle-answers", {}, "评论 · " + detail.comment_count),
        ...detail.comments.map((comment, at) => answer(detail, comment, names, at + 1)),
        ...(!forum?.readOnly ? [h("div.circle-dock", {}, h("button.circle-answer", {
          onclick: withProfile(() => publish(null, detail)) }, icon("pen"), "写评论"))] : []));
    } else {
      const views = {
        feed: item => card(item), favorites: item => card(item), legacy: item => card(item), notifications: notice, cases: receipt,
        blocks: item => h("div.circle-block", {}, h("b", {}, display(item)), action("解除屏蔽", () => block(item, false)))
      };
      const nothing = { favorites: "还没有收藏。可以收藏少女们的动态，随时回来查看。", legacy: "没有待收藏的旧动态。已收藏的动态可在「我的收藏」中查看。",
        feed: world ? forum.readOnly ? "暂时还没有帖子" : "还没有帖子，来开个头吧" : "和少女们分享今天的第一件小事吧", notifications: "暂时没有新互动",
        cases: "还没有处理记录", blocks: "还没有屏蔽玩家" };
      const list = items.map(views[tab]);
      if (!list.length) list.push(empty({ favorites: "star", notifications: "bell", blocks: "hide", cases: "shield" }[tab] || (world ? "globe" : "heart"), nothing[tab]));
      if (transition && (tab === "feed" || tab === "legacy")) {
        list.unshift(h("p.circle-legacy-note", {}, "少女们升级前的动态可在「旧动态」中收藏，包括已满 30 天的动态。",
          legacyUntil === null ? "收藏期限尚未开始。" : "请在 " + when(legacyUntil) + " 前收藏，逾期将删除未收藏的旧动态。"));
      }
      if (cursor) list.push(h("button.btn.more-posts", { onclick: () => run(() => listMore()) }, "查看更多"));
      const unseen = tab === "notifications" && items.filter(item => !item.read);
      if (unseen.length) list.unshift(action("将当前列表标为已读", () => run(async () => {
        while (unseen.length) {
          const batch = unseen.splice(0, 100);
          await send("read", { notification_ids: batch.map(item => item.notification_id) });
          for (const item of batch) item.read = true;
          paint();
        }
      }), "check"));
      feed.replaceChildren(...list);
    }
    if (!world) host.bindAvatarImages(feed);
    if (busy) syncActions();
  }
  async function show(post_id, commentId) {
    const result = await send("detail", { post_id });
    if (!detail) lastScroll = scroller.scrollTop;
    detail = result.post;
    focusComment = commentId;
    paint();
    scroller.scrollTop = 0;
    if (commentId) reveal(commentId);
  }
  async function list(more) {
    const saved = tab === "favorites", legacy = tab === "legacy";
    const timeline = !world && (saved || legacy || tab === "feed");
    const result = await send(timeline ? "feed" : tab, { limit: 12,
      ...(timeline ? { recent_comments: true } : {}), ...(saved ? { favorites_only: true } : {}),
      ...(legacy ? { legacy_only: true } : {}),
      ...(more ? { before: cursor } : {}) });
    if (timeline) syncLegacy(result);
    if (legacy && legacyUntil === undefined) return reload("feed");
    if (!more && tab === "feed") noteSeen(host, name, result.items);
    cursor = result.next_before;
    items = more ? items.concat(result.items) : result.items;
    loaded = true;
    paint();
  }
  async function listMore() { if (cursor) await list(true); }
  async function reload(next = tab) {
    tab = next;
    detail = cursor = null;
    items = [];
    failed = loaded = false;
    scroller.scrollTop = 0;
    paint();
    await list(false);
  }
  void run(async () => {
    await reload();
    await invite?.check();
  });
  return { current, destroy };
}
