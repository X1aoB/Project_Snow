(() => {
  "use strict";
  const $ = selector => document.querySelector(selector);
  const login = $(".review-login"), tools = $(".review-tools"), list = $(".review-list");
  const token = $("#token"), state = $("#state"), note = $("#note"), more = $("#more"), left = $("#left");
  const scoped = document.body.dataset.entry === "pair";
  if (scoped) {
    $("#credential-name").textContent = "审核一次性凭证";
    $("#instructions").textContent = "在小吉终端「我的 → 审核中心」再次验证身份后，将凭证粘贴到这里。离开时请退出审核。";
  }
  const reasons = {spam: "广告或刷屏", abuse: "辱骂或骚扰", privacy: "个人信息", other: "其他",
    politics: "涉政", sexual: "色情低俗", illegal: "暴力或违法"};
  const actions = {dismiss: "保留", remove: "仅下架", warn: "下架并警告", mute_7d: "下架并禁言 7 天",
    mute_30d: "下架并禁言 30 天", mute_forever: "下架并永久禁言", unmute: "解除本案禁言",
    uphold: "维持原处理", restore: "申诉通过并撤销处理"};
  // How heavy a decision is. Only the look depends on it.
  const weights = {warn: "warn", mute_7d: "mute", mute_30d: "mute", mute_forever: "final"};
  const roles = {post: "原帖", parent: "上级评论", reply: "回复"};
  let key = "", generation = 0, before = null, timer = 0, checkExpiry = null;
  const when = ms => new Date(ms).toLocaleString("zh-CN");
  const name = author => author.nickname + " · " + author.player_id;
  function add(target, type, value, style) {
    const element = document.createElement(type);
    if (value != null) element.textContent = value;
    if (style) element.className = style;
    target.appendChild(element);
    return element;
  }
  // Keep the same-origin signal on WebKit POSTs even under the document's no-referrer policy.
  // Never send a path, query or fragment. Redirects and off-origin requests are forbidden.
  const localRequest = { mode: "same-origin", redirect: "error", credentials: "omit", cache: "no-store",
    referrer: location.origin + "/", referrerPolicy: "same-origin" };
  let heartbeat = 0, cutoff = 0, end = 0, steadyEnd = 0, checking = null;
  const expired = () => Date.now() >= end || performance.now() >= steadyEnd;
  const remain = () => {
    const ms = Math.min(end - Date.now(), steadyEnd - performance.now());
    left.textContent = scoped && key && ms > 0 ? "约 " + Math.ceil(ms / 60000) + " 分钟后自动锁定" : "";
  };
  function exit(close = false) {
    if (scoped && key && close === true) {
      void fetch("./leave", { ...localRequest, method: "POST", keepalive: true, body: "{}",
        headers: { "Content-Type": "application/json", Authorization: "SnowReview " + key } }).catch(() => {});
    }
    generation++;
    clearTimeout(timer);
    clearTimeout(cutoff);
    clearInterval(heartbeat);
    end = steadyEnd = 0;
    checking = null;
    list.hidden = false;
    login.querySelector("button").disabled = false;
    checkExpiry = null;
    token.value = key = note.textContent = left.textContent = "";
    state.selectedIndex = 0;
    tools.hidden = more.hidden = true;
    login.hidden = false;
    list.replaceChildren();
  }
  async function request(path, body, current, ticket = "") {
    // A stalled loopback request must not leave a readable queue indefinitely.
    // Abort the request, never replay a decision whose outcome is unknown.
    const controller = scoped ? new AbortController() : null;
    const watchdog = controller && setTimeout(() => controller.abort(), 12000);
    try {
      const response = await fetch("./" + path, {
        ...localRequest, method: "POST", signal: controller?.signal,
        headers: {"Content-Type": "application/json", Authorization: ticket ? "SnowPair " + ticket :
          (scoped ? "SnowReview " : "Bearer ") + key},
        body: JSON.stringify(body)
      });
      if (current !== generation) return null;
      if (response.status === 403) {
        exit();
        note.textContent = scoped ? "凭证失效或权限已变更，请在审核中心重新验证。" : "管理令牌无效，请重新输入。";
        return null;
      }
      if (!response.ok) {
        note.textContent = response.status === 409 || response.status === 404
          ? "案件已变化，请刷新后核对。" : "操作失败，请核对输入或刷新后检查处理结果。";
        return null;
      }
      const result = await response.json();
      if (current !== generation) return null;
      if (scoped && key && expired()) { expire(); return null; }
      return result;
    } catch (_) {
      if (current === generation) note.textContent = "无法确认结果，请刷新核对后再操作。";
      return null;
    } finally {
      if (watchdog) clearTimeout(watchdog);
    }
  }
  function reports(target, item) {
    add(target, "h3", "举报说明（" + item.report_count + "）");
    const lines = add(target, "ol", null, "review-reports");
    function show(rows) {
      for (const row of rows) {
        add(lines, "li", reasons[row.reason] + " · " + when(row.created_ms) + " · " + (row.text || "未填写说明"));
      }
    }
    show(item.reports);
    let offset = item.next_offset;
    if (offset == null) return;
    const button = add(target, "button", "更多举报说明");
    button.onclick = async () => {
      button.disabled = true;
      const page = await request("reports", {case_id: item.case_id, offset}, generation);
      button.disabled = false;
      if (!page) return;
      show(page.items);
      offset = page.next_offset;
      button.hidden = offset == null;
    };
  }
  function controls(card, item) {
    const pending = item.status === "pending";
    const choices = pending ? ["dismiss", "remove", "warn", "mute_7d", "mute_30d", "mute_forever"]
      : (item.status === "appealing" ? ["uphold", "restore"] : []);
    if (item.penalty && item.penalty !== "warn" && !item.lifted &&
        (item.until_ms == null || item.until_ms > Date.now())) choices.push("unmute");
    if (!choices.length) return;
    card.classList.add("review-open");
    const box = add(card, "section", null, "review-decision");
    let category;
    if (pending) {
      add(box, "p", "一般违规：第 1 次警告，第 2 次禁言 7 天，第 3 次起 30 天或永久。涉政、色情和违法：第 1 次就禁言，严重的永久。", "review-ladder");
      category = add(add(box, "label", "警告或禁言的原因"), "select");
      for (const [code, label] of Object.entries(reasons)) add(category, "option", label).value = code;
      category.value = item.reason;
    }
    const input = add(add(box, "label", "审核说明（仅管理端可见）"), "textarea");
    input.maxLength = 400;
    input.required = true;
    for (const action of choices) {
      const button = add(box, "button", actions[action]);
      button.dataset.weight = weights[action] || "";
      button.onclick = async () => {
        if (!input.value.trim()) {
          input.focus();
          note.textContent = "请填写审核说明。";
          return;
        }
        const payload = {case_id: item.case_id, action, text: input.value.trim()};
        if (action === "warn" || action.startsWith("mute_")) payload.reason = category.value;
        if (!window.confirm("确认对 " + name(item.author) + " 执行「" + actions[action] + "」？")) return;
        const buttons = box.querySelectorAll("button");
        buttons.forEach(el => { el.disabled = true; });
        const result = await request("decide", payload, generation);
        if (result) await load();
        else buttons.forEach(el => { el.disabled = false; });
      };
    }
  }
  function show(item) {
    const card = add(list, "article", null, "review-case"), head = add(card, "header", null, "review-summary");
    add(head, "h2", item.deleted ? "内容已删除或到期" : item.title);
    const facts = add(head, "p", null, "review-facts");
    add(facts, "span", reasons[item.reason], "review-reason");
    add(facts, "time", when(item.created_ms));
    add(facts, "span", item.case_id);
    const evidence = add(card, "div", null, "review-evidence");
    const person = add(evidence, "p", null, "review-person");
    add(person, "strong", name(item.author));
    person.append(" · 有效违规 " + item.violation_count + " 次" +
      (item.status === "pending" ? " · 如判定违规，将是第 " + (item.violation_count + 1) + " 次" : ""));
    if (item.mute) add(evidence, "p", "当前禁言" +
      (item.mute.until_ms == null ? "（永久）" : "至 " + when(item.mute.until_ms)) +
      " · " + reasons[item.mute.reason], "review-banned");
    if (!item.deleted) {
      add(evidence, "h3", item.comment_id ? "被举报的评论" : "被举报的帖子");
      add(evidence, "pre", item.text, "review-original");
      if (item.context.length) {
        add(evidence, "h3", "相关内容");
        const section = add(evidence, "ol", null, "review-context");
        for (const row of item.context) {
          const line = add(section, "li", roles[row.relation] + " · " + name(row.author) + " · " + when(row.created_ms));
          add(line, "pre", row.text);
        }
      }
      reports(evidence, item);
    } else {
      add(evidence, "p", "这里只保留审核记录。通过申诉可撤销处罚，已删除的内容不会恢复。");
    }
    const history = add(evidence, "section", null, "review-history");
    for (const record of Object.values(item.history).sort((a, b) => a.created_ms - b.created_ms)) {
      add(history, "h3", (actions[record.action] || "作者申诉") + " · " + when(record.created_ms));
      if (record.operator) add(history, "small", "审核员编号 " + record.operator);
      add(history, "pre", record.text);
    }
    controls(card, item);
    return card;
  }
  async function load(cursor) {
    if (!key) return;
    clearTimeout(timer);
    checkExpiry = null;
    const current = ++generation;
    note.textContent = "正在读取…";
    more.hidden = true;
    list.replaceChildren();
    const started = Date.now(), tick = performance.now();
    const page = await request("cases", {status: state.value, before: cursor || null}, current);
    if (!page) return;
    before = page.next_before;
    const deadlines = new Map();
    for (const item of page.items) {
      const card = show(item);
      if (item.expires_ms != null) deadlines.set(card, item.expires_ms - page.server_ms);
    }
    // Use server-relative lifetimes. Recheck after a sleeping tab resumes.
    checkExpiry = () => {
      clearTimeout(timer);
      const elapsed = Math.max(0, Date.now() - started, performance.now() - tick);
      let next = Infinity;
      for (const [card, lifetime] of deadlines) {
        if (elapsed >= lifetime) {
          card.replaceChildren();
          add(card, "p", "原帖已到期。请刷新查看仍可处理的申诉。");
          deadlines.delete(card);
        } else next = Math.min(next, lifetime - elapsed);
      }
      if (deadlines.size) timer = setTimeout(checkExpiry, Math.min(Math.ceil(next), 2147483647));
      else checkExpiry = null;
    };
    checkExpiry();
    more.hidden = before == null;
    note.textContent = page.items.length ? "本页 " + page.items.length + " 件" : "此队列暂无案件。";
  }
  function expire() {
    exit();
    note.textContent = "审核时限已到，请在审核中心重新验证。";
  }
  async function verify() {
    if (!scoped || !key || document.hidden) return;
    if (expired()) return expire();
    const current = generation;
    if (checking === current) return;
    checking = current;
    const result = await request("status", {}, current);
    if (checking === current) checking = null;
    if (current !== generation) return;
    if (!result || !(result.valid_ms > 0)) {
      exit(true);
      note.textContent = "无法核实当前审核权限，已关闭案件。请重新验证。";
      return;
    }
    list.hidden = document.hidden;
  }
  login.onsubmit = async event => {
    event.preventDefault();
    const supplied = token.value.trim();
    token.value = "";
    if (!supplied) return;
    if (scoped) {
      const started = Date.now(), tick = performance.now(), current = ++generation;
      login.querySelector("button").disabled = true;
      const reply = await request("exchange", {}, current, supplied);
      login.querySelector("button").disabled = false;
      if (current !== generation || !reply) return;
      const remaining = reply.valid_ms - Math.max(0, Date.now() - started, performance.now() - tick);
      if (!/^wr_[A-Za-z0-9_-]{43}$/.test(reply.key) || !Number.isSafeInteger(reply.valid_ms) ||
          reply.valid_ms > 600000 || !(remaining > 0)) return expire();
      key = reply.key;
      end = started + reply.valid_ms;
      steadyEnd = tick + reply.valid_ms;
      cutoff = setTimeout(expire, remaining);
      heartbeat = setInterval(() => { remain(); void verify(); }, 15000);
      remain();
      list.hidden = document.hidden;
    } else key = supplied;
    login.hidden = true;
    tools.hidden = false;
    load();
  };
  $("#leave").onclick = () => exit(true);
  $("#refresh").onclick = state.onchange = () => load();
  more.onclick = () => load(before);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && checkExpiry) checkExpiry();
    if (scoped && key) {
      list.hidden = true;
      if (!document.hidden) void verify();
    }
  });
  window.addEventListener("pagehide", () => exit(true));
})();
