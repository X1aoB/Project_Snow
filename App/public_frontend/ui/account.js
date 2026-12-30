// 设置 · 账号与记录。没登录也能导出和导入；登录后多出云端记录、设备和安全。
import { h, icon, loadOptionalModule, ask, menu, sheet, toast, clock, dayLabel, ownDay, shortTime } from "/ui/dom.js";
import { bytes, group, row, toggle } from "/ui/parts.js";
import { accountProblem, addPasskey, confirmed, openLogin, passkeysReady, showRecoveryCodes } from "/ui/login.js";
import { exportAll, chooseBackup, openStorage } from "/ui/backup.js";

const post = (host, path, body = {}) => host.v2(`/account${path}`, { method: "POST", body: JSON.stringify(body) });
const masked = email => email.replace(/^(.{1,3})[^@]*/, "$1•••");
const when = time => ownDay(time) === ownDay() ? Date.now() - time < 300000 ? "刚刚" : `今天 ${clock(time)}` : shortTime(time);

// The last sync still reports progress. Keep the device list on screen, and
// don't race another authenticated read against revoking this session.
const leaving = new WeakMap(), deviceReads = new WeakMap();
async function readDevices(host, session) {
  const frozen = leaving.get(host);
  if (frozen?.current === session) return frozen;
  const active = deviceReads.get(host);
  if (active?.session === session) return active.pending;
  const pending = host.v2("/account/sessions");
  deviceReads.set(host, { session, pending });
  try { return await pending; }
  finally { if (deviceReads.get(host)?.pending === pending) deviceReads.delete(host); }
}

export async function accountPage(host, redraw) {
  const { account: me } = host.state, site = host.state.config?.accounts, offered = site?.enabled === true, attempt = action => async (...args) => {
    try { return await action(...args); } catch (error) { if (error?.name !== "AbortError" && error?.name !== "NotAllowedError") toast(accountProblem(host, error)); return false; }
  };
  const offline = host.state.config?.offline_preview;
  const head = [h("h1", { tabIndex: -1 }, offered ? "账号与记录" : "聊天记录"),
    ...(offline ? [h("p.note", {}, "本机前瞻中的账号和云端记录也保存在这台电脑上。请使用测试数据。")] :
      host.state.config?.local_connected ? [h("p.note", {}, "本机版的账号和同步记录保存在这台电脑上，与线上账号分开。")] : [])], files = group("备份与存储",
    row("加密备份", "用密码保护单聊、群聊、收藏和手账。密码只在本机使用，请单独保管。", h("button.btn.sm", { onclick: () => void exportAll(host, true) }, icon("key"), "加密导出")),
    row("导出全部记录", `明文 JSON 文件，不含 API Key。${offered ? "不登录也能用。" : ""}`, h("button.btn.sm", { onclick: () => void exportAll(host) }, icon("out"), "导出")),
    row("核对备份", "检查文件能否打开，看看还有多少条消息没备份。只在本机核对，不会导入。", h("button.btn.sm", { onclick: () => chooseBackup(host, { checkOnly: true }) }, icon("search"), "核对文件")),
    row("导入备份", "支持 1.x 导出的 JSON、群聊记录和加密备份。重复导入只补缺失的记录。", h("button.btn.sm", { onclick: () => chooseBackup(host) }, icon("inb"), "选择文件")),
    row("这台设备上的记录", "查看消息数量、存储空间或清空记录。", h("button.btn.sm", { onclick: () => void openStorage(host) }, "管理")));
  if (host.legacyGuest?.()) head.push(h("p.note", {}, "这里有未绑定账号的旧版本记录。请先导出备份，再登录你自己的账号，选择「导入备份」。"));
  if (!me?.signed_in) return [...head, h("p", {}, offline || host.state.config?.local_connected ? "不登录也能导出备份。注册后，可以换一个浏览器试试同步。" : offered ? `登录后，记录能存到云端，换设备接着聊。` : "聊天记录只存在这台设备上，可以随时导出。"),
    offered ? h("section.grp.card", {}, face(host), h("div", {}, h("b", {}, "还没登录")),
      h("div.card-do", {}, h("button.btn", { onclick: async () => { if (await openLogin(host, { mode: "register" })) redraw(); } }, "注册"),
        h("button.btn.primary", { onclick: async () => { if (await openLogin(host)) redraw(); } }, "登录"))) : null, files];

  const who = me.account, closing = who.purge_after_ms, safely = (action, why) => attempt(() => confirmed(host, action, why));
  const refresh = async () => { await host.loadAccount(); redraw(); };

  // ---------- 登录方式 ----------
  const linkEmail = safely(async () => {
    const email = h("input", { type: "email", autocomplete: "email", placeholder: "邮箱", "aria-label": "邮箱" }), code = h("input", { inputMode: "numeric", autocomplete: "one-time-code", maxLength: 6, placeholder: "6 位验证码", "aria-label": "验证码" }), note = h("p.note", { hidden: true }), error = h("p.error", { role: "alert" });
    let challenge = "";
    // Asks for the proof now rather than after the address has been typed.
    await post(host, "/passkey/options", { purpose: "register" }).catch(problem => { if (problem.message === "confirmation_required") throw problem; });
    const form = h("form.stack", { id: "link-email", onsubmit: async event => {
      event.preventDefault();
      error.textContent = "";
      try {
        if (!challenge) {
          const reply = await post(host, "/code", { email: email.value.trim(), purpose: "link" });
          challenge = reply.challenge_id;
          email.readOnly = true;
          note.hidden = code.parentElement.hidden = false;
          note.textContent = reply.preview_code ? `本机预览不发邮件，验证码是 ${reply.preview_code}` : "已提交发信请求，验证码 10 分钟内有效。";
          submit.textContent = "绑定";
          return code.focus();
        }
        await post(host, "/email", { challenge_id: challenge, code: code.value.trim() });
        box.close();
        toast("邮箱绑定好了");
        await refresh();
      } catch (problem) { error.textContent = accountProblem(host, problem); }
    } }, h("label.field", {}, icon("mail"), email), h("label.field", { hidden: true }, code), note, error), submit = h("button.btn.primary", { type: "submit", onclick: () => form.requestSubmit() }, "发送验证码");
    const box = sheet({ title: who.email ? "换一个邮箱" : "绑定邮箱", body: [form], foot: [submit] });
    email.focus();
  }, "改登录方式前，确认一次是你。");
  const changePassword = safely(async () => {
    await post(host, "/passkey/options", { purpose: "register" }).catch(problem => { if (problem.message === "confirmation_required") throw problem; });
    const name = h("input", { autocomplete: "nickname", maxLength: 64, placeholder: "用户名，可以和别人重名", "aria-label": "用户名", value: who.username || "" }), password = h("input", { type: "password", autocomplete: "new-password", maxLength: 128, placeholder: "新密码，至少 8 位", "aria-label": "新密码" }), error = h("p.error", { role: "alert" });
    const form = h("form.stack", { onsubmit: async event => {
      event.preventDefault();
      try { await post(host, "/password", { username: name.value.trim(), password: password.value }); box.close(); toast("密码改好了，其他设备已经退出"); await refresh(); } catch (problem) { error.textContent = problem.message === "invalid_request" ? "密码至少 8 位。" : accountProblem(host, problem); }
    } }, h("label.field", {}, icon("user"), name), h("label.field", {}, icon("key"), password), error);
    const box = sheet({ title: who.has_password ? "改用户名和密码" : "设置密码", note: who.email ? "用邮箱和这个密码登录。改完后，其他设备要重新登录。" : "改完后，其他设备要重新登录。", body: [form], foot: [h("button.btn.primary", { onclick: () => form.requestSubmit() }, "保存")] });
    name.focus();
  }, "改密码前，确认一次是你。");
  const newPasskey = safely(async () => { await addPasskey(host); toast("通行密钥加好了，下次可以直接用它登录"); await refresh(); }, "添加通行密钥前，确认一次是你。");
  const ways = event => menu(event.currentTarget, [
    host.state.config.accounts.email !== false && { label: who.email ? "换邮箱" : "绑定邮箱", icon: "mail", run: linkEmail }, { label: who.has_password ? "改用户名和密码" : "设置密码", icon: "key", run: changePassword },
    passkeysReady(host) ? { label: who.passkeys ? `再加一把通行密钥（已有 ${who.passkeys} 把）` : "添加通行密钥", icon: "pass", run: newPasskey } : null]);

  // ---------- 退出 ----------
  const leave = attempt(async () => {
    const cloud = me.records?.enabled, wipe = h("input", { type: "checkbox" });
    if (leaving.has(host) || host.state.account?.session_id !== me.session_id) return;
    // A cloud redraw may arrive while the confirmation dialog is open, before
    // submission. Hold the same snapshot across both the prompt and revocation.
    const snapshot = { current, sessions };
    const release = () => {
      if (!submit.disabled && leaving.get(host) === snapshot) leaving.delete(host);
    };
    const finish = attempt(async () => {
      if (submit.disabled || leaving.get(host) !== snapshot || host.state.account?.session_id !== me.session_id) return;
      cancel.disabled = submit.disabled = wipe.disabled = true;
      try { await signOut(); }
      finally {
        cancel.disabled = submit.disabled = wipe.disabled = false;
        if (!box.dialog.open) release();
      }
    });
    const cancel = h("button.btn", { onclick: () => box.close() }, "取消"), submit = h("button.btn.primary", { onclick: finish }, "退出");
    const box = sheet({ title: "退出登录？", onclose: release, note: cloud ? "云端的记录还在，下次登录就能接着聊。" : "本机记录会单独保存，再次登录这个账号才能看到。", body: [h("label.tick", {}, wipe, h("span", {}, h("b", {}, "把这台设备上的聊天记录也删掉"), h("small", {}, cloud ? "公用电脑建议勾选。云端不受影响。" : "云端没有备份，删掉就找不回来了。")))], foot: [cancel, submit] });
    leaving.set(host, snapshot);
    async function signOut() {
      const { syncBeforeSignOut, forgetCloud, holdForSignOut, releaseAfterSignOut } = await loadOptionalModule("/ui/cloud.js");
      // Whatever is still waiting goes up before the door closes.
      if (cloud && !await syncBeforeSignOut(host) && wipe.checked && !await ask({ title: "还有记录没存到云端", note: host.state.cloud?.problem || "现在退出并删掉，没存上去的就找不回来了。", action: "还是删掉", danger: true })) return;
      await deviceReads.get(host)?.pending.catch(() => {});
      if (host.state.account?.session_id !== me.session_id) return;
      await holdForSignOut();
      host.state.changingAccount += 1;
      try {
        if (host.state.account?.session_id !== me.session_id) return;
        await post(host, "/sign-out", { scope: "this" });
        // First the page has to know that nobody is signed in; everything after this redraws it.
        host.setAccount({ signed_in: false, documents: me.documents, passkeys: me.passkeys });
      } finally { host.state.changingAccount -= 1; releaseAfterSignOut(); }
      if (host.state.credential !== host.constants.LOCAL_DEMO_SESSION) host.clearCredential();
      try {
        if (wipe.checked) { await host.clearAllHistory({ local: true }); await forgetCloud(host); }
      } finally { host.leaveAccountSpace(true); }
    }
  });

  // ---------- 云端记录 ----------
  const readable = host.state.storageAvailable && host.groupHistoryAvailable();
  const syncNote = readable ? "打开时同步，记录变动后空闲 30 秒自动同步。离开一分钟后回来会检查更新。换设备前可点「现在同步」。服务器加密保存记录。" : "暂时读不到完整的本机记录。请刷新后再试。";
  const records = me.records, cloud = host.state.cloud || {}, cloudGroup = records && !closing ? group("云端记录",
    row("把聊天记录存到云端", syncNote, toggle("把聊天记录存到云端", records.enabled, attempt(async next => {
      const { offerRecords, turnOff } = await loadOptionalModule("/ui/cloud.js");
      if (next) { await offerRecords(host); return Boolean(host.state.account?.records?.enabled); }
      const chatOnly = records.chat_only_disable === true;
      const expected = { session: me.session_id, chatOnly, timeline: records.timeline };
      const scope = chatOnly ? "删除服务器上的聊天记录副本，保留账号收件箱和各设备本地记录。"
        : "当前服务会同时删除云端聊天记录和账号收件箱里的来信。各设备本地记录会保留。";
      const note = scope + "再次开启同步时，本机记录可重新上传。后台来信许可不会取消，仍可能产生费用。如需停用，请到「通讯线路」关闭。";
      if (!await ask({ title: "关掉云端记录？", note, action: "关掉并删除", danger: true })) return false;
      const done = await confirmed(host, async () => {
        try { await turnOff(host, expected); return true; }
        catch (error) {
          if (error.message !== "record_space_changed") throw error;
          await refresh();
          toast("云端副本已更换，本次未删除。请重新核对后再操作。");
          return false;
        }
      }, "删除云端副本前，确认一次是你。");
      if (done) redraw();
      return Boolean(done);
    }), { disabled: !readable && !records.enabled })),
    records.enabled ? row(`已用 ${bytes(records.used_bytes)}，共 ${bytes(records.quota_bytes)}`, [
      cloud.working ? "正在同步……" : cloud.problem || cloud.waiting || (cloud.pending || !cloud.at ? "等待同步" : "记录已同步"),
      cloud.at ? "上次成功 " + dayLabel(cloud.at) + " " + clock(cloud.at) : "本机还没有成功同步过"
    ].join(" · "),
      h("span.meter", { role: "img", "aria-label": `用了 ${(records.used_bytes / records.quota_bytes * 100).toFixed(1)}%` }, h("i", { style: { width: `${Math.max(1, records.used_bytes / records.quota_bytes * 100)}%` } })),
      h("button.btn.sm", { disabled: cloud.working || !readable, onclick: attempt(async () => {
        const { requestSync, offerRecords } = await loadOptionalModule("/ui/cloud.js");
        if (host.state.account?.session_id !== me.session_id) return;
        if (host.state.cloud?.paused) return offerRecords(host);
        requestSync(host, "manual");
      }) }, cloud.paused ? "加入同步" : "现在同步")) : null) : null;

  // ---------- 设备和安全 ----------
  const { current, sessions } = await readDevices(host, me.session_id), devices = group("登录过的设备",
    sessions.map(item => row([icon("dev"), ` ${item.label}`], item.session_id === current ? `这台设备 · ${when(item.last_used_ms)}` : `${when(item.last_used_ms)}用过 · ${dayLabel(item.created_ms)}登录`,
      item.session_id === current ? null : h("button.btn.sm", { onclick: attempt(async () => { await post(host, "/sign-out", { scope: "one", session_id: item.session_id }); toast("那台设备已经退出"); redraw(); }) }, "退出"))),
    sessions.length > 2 ? row("其他设备", "不认识的设备多的话，一次全部退出。", h("button.btn.sm", { onclick: attempt(async () => { await post(host, "/sign-out", { scope: "others" }); toast("其他设备都退出了"); redraw(); }) }, "全部退出")) : null);
  const safety = group("安全",
    row("恢复码", `${site.email === false ? "忘了密码" : "收不到邮件"}时用它登录，${who.recovery_codes_left ? `还剩 ${who.recovery_codes_left} 个` : "现在没有"}。`, h("button.btn.sm", { onclick: safely(async () => { const { recovery_codes: codes } = await post(host, "/recovery-codes"); await showRecoveryCodes(codes); await refresh(); }, "生成新恢复码前，确认一次是你。旧的会作废。") }, who.recovery_codes_left ? "重新生成" : "生成")),
    who.role === "admin" ? null : row("注销账号", `7 天内可以反悔，之后云端数据全部删除。`, h("button.btn.sm.danger", { onclick: safely(async () => {
      if (!await ask({ title: "注销账号？", note: "7 天后，邮箱、云端记录、托管的 Key 都会删除，找不回来。这台设备上的记录还在。", action: "注销", danger: true })) return;
      await post(host, "/close"); toast("7 天后注销，这之前随时可以反悔"); await refresh();
    }, "注销前，确认一次是你。") }, "注销")));

  return [...head, h("p", {}, "记录在这台设备上始终有一份完整的，云端是加密的副本。"),
    closing ? h("div.trouble", {}, h("span", {}, h("b", {}, "账号正在注销。"), ` ${dayLabel(closing)} ${clock(closing)} 之后全部删除。`), h("span.fix", {}, h("button.btn.sm.primary", { onclick: attempt(async () => { await post(host, "/reopen"); toast("账号留下来了"); await refresh(); }) }, "不注销了"))) : null,
    h("section.grp.card", {}, face(host), h("div", {}, h("b", {}, who.username || "分析员"), h("small", {}, [who.email && masked(who.email), `已登录 ${sessions.length} 台设备`, who.role === "admin" && "管理员"].filter(Boolean).join(" · "))),
      h("button.btn.sm", { "aria-haspopup": "menu", onclick: ways }, "管理登录方式"), h("button.btn.sm", { onclick: leave }, "退出")),
    me.world_review?.available && who.role === "admin" ? group(me.world_review.online ? "世界圈管理" : "审核中心",
      row("世界圈", me.world_review.online ? [
        h("span.world-notice", { role: "status" }, "仅站长"), "　验证身份后可处理帖子、评论、举报和申诉。"
      ] : "验证身份后，在私有审核台处理举报和申诉。",
        h("button.btn.sm", { onclick: attempt(async () => (await loadOptionalModule("/ui/review.js")).openReview(host)) },
          me.world_review.online ? "打开世界圈管理" : "打开审核中心"))) : null,
    cloudGroup, files, devices, safety];
}
function face(host) {
  const holder = document.createElement("template");
  holder.innerHTML = host.analystAvatarMarkup();
  return holder.content.firstElementChild;
}
