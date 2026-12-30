// 登录、注册，和做重要操作前「再确认一次是你」。
import { h, icon, loadOptionalModule, sheet, toast, segmented, loadStyles } from "/ui/dom.js";
import { agreement } from "/ui/legal.js";
import { clientDevice } from "/modules/client-device.mjs";
import { humanToken } from "/ui/turnstile.js";

const PROBLEMS = {
  review_unavailable: "审核资格已失效，请刷新账号状态。",
  email_invalid: "邮箱看起来不对，检查一下。", code_too_soon: "刚刚发过一封，等一会儿再发。", confirmation_mismatch: "这不是当前账号的登录方式。", challenge_expired: "验证码不对，或者已经过期。",
  code_wrong: "验证码不对。", code_expired: "验证码过期了，重新获取一个。", code_missing: "先获取邮箱验证码。",
  password_wrong: "邮箱或密码不对。", recovery_code_wrong: "这个恢复码不对，或者已经用过。", username_invalid: "用户名最多 24 个字，可以用中文、字母、数字、空格、下划线或短横线。", password_length: "密码至少 8 位。", password_mismatch: "两次输入的密码不一样。",
  identity_taken: "这个邮箱已经被别的账号用了。", email_taken: "这个邮箱已经注册过了，直接登录吧。", email_unregistered: "这个邮箱还没有注册。填好用户名和密码，就用这个验证码注册。",
  passkey_rejected: "这把通行密钥没有通过。", passkey_exists: "这把通行密钥已经添加过了。", agreement_required: "说明更新了，请再看一遍并勾选。", already_signed_in: "已经登录了。",
  rate_limit_exceeded: "试得太多次了，过一会儿再来。", sign_in_required: "登录已经过期，请重新登录。", turnstile_required: "人机验证没有通过，请再试一次。",
  local_mail_unavailable: "这个邮箱暂时无法收信。请配置本机发件箱并刷新，或使用测试邮箱。",
  record_session_changed: "当前账号已更换，请核对账号后重新操作。",
  email_unavailable: "网站现在发不了验证码，晚些再来。" };
export const accountProblem = (host, error) => PROBLEMS[error?.message] || host.displayError(error);

// ---------- 通行密钥 ----------
const encode = buffer => btoa(String.fromCharCode(...new Uint8Array(buffer))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const decode = text => Uint8Array.from(atob(text.replace(/-/g, "+").replace(/_/g, "/")), char => char.charCodeAt(0));
export const passkeysReady = host => Boolean(host.state.account?.passkeys && window.PublicKeyCredential && navigator.credentials);
async function askPasskey(host) {
  const { rp_id: rpId, challenge } = await host.v2("/account/passkey/options", { method: "POST", body: JSON.stringify({ purpose: "sign_in" }) });
  const answer = await navigator.credentials.get({ publicKey: { rpId, challenge: decode(challenge), userVerification: "required", timeout: 120000 } });
  return { credential_id: encode(answer.rawId), client_data: encode(answer.response.clientDataJSON), authenticator_data: encode(answer.response.authenticatorData), signature: encode(answer.response.signature) };
}
export async function addPasskey(host) {
  const { rp_id: id, challenge, user } = await host.v2("/account/passkey/options", { method: "POST", body: JSON.stringify({ purpose: "register" }) });
  const made = await navigator.credentials.create({ publicKey: { rp: { id, name: "小吉终端" }, challenge: decode(challenge), timeout: 120000, attestation: "none",
    user: { id: new TextEncoder().encode(user.id), name: user.name, displayName: user.name }, pubKeyCredParams: [{ type: "public-key", alg: -7 }, { type: "public-key", alg: -257 }],
    authenticatorSelection: { residentKey: "required", userVerification: "required" } } });
  return host.v2("/account/passkey", { method: "POST", body: JSON.stringify({ label: deviceName(host), passkey: { credential_id: encode(made.rawId), client_data: encode(made.response.clientDataJSON),
    authenticator_data: encode(made.response.getAuthenticatorData()), public_key: encode(made.response.getPublicKey()) } }) });
}
export function deviceName(host) {
  const shell = clientDevice(host);
  if (shell) return shell.device;
  const agent = navigator.userAgent, system = /Android/.test(agent) ? "安卓手机" : /iPhone/.test(agent) ? "iPhone" : /iPad/.test(agent) ? "iPad" : /Windows/.test(agent) ? "Windows" : /Mac OS/.test(agent) ? "Mac" : /Linux/.test(agent) ? "Linux" : "";
  const browser = /Edg\//.test(agent) ? "Edge" : /Firefox\//.test(agent) ? "Firefox" : /Chrome\//.test(agent) ? "Chrome" : /Safari\//.test(agent) ? "Safari" : "";
  return [system, browser].filter(Boolean).join(" · ") || "浏览器";
}

export async function showRecoveryCodes(codes) {
  await loadStyles("/ui/panels.css");
  return new Promise(resolve => {
    const box = sheet({ title: "存好这 8 个恢复码", note: "密码忘了，或者收不到邮件时，用它登录。每个只能用一次，只在这里显示这一次。", onclose: resolve, body: [h("div.codes", {}, codes.map(code => h("span", {}, code)))], foot: [
      h("button.btn", { onclick: async () => { const { saveFile } = await import("/ui/parts.js"); saveFile(new Blob([`小吉终端恢复码，每个只能用一次\n\n${codes.join("\n")}\n`], { type: "text/plain;charset=utf-8" }), "小吉终端恢复码.txt"); } }, icon("out"), "存成文件"),
      h("button.btn.primary", { onclick: () => box.close() }, "我存好了")] });
  });
}

// The ticks a visitor gave on this device: the documents agreed to (per version) and 「记住本设备」.
const AGREED = "project-snow-public:agreed-documents", REMEMBER = "project-snow-public:remember-device";

/** Sign in, register, or prove once more who is there. Resolves true when it worked.
 * 登录和注册是两个页面，各有标题和自己的方式；底下一行在两者之间切换。 */
export async function openLogin(host, { confirm = false, why = "", mode = "sign-in", reviewSession = "" } = {}) {
  await Promise.all([loadStyles("/ui/forms.css"), loadStyles("/ui/panels.css")]);
  const canReview = () => {
    const me = host.state.account;
    return confirm && me?.session_id === reviewSession && me.signed_in && me.account?.role === "admin" &&
      !me.account.purge_after_ms && me.world_review?.available === true;
  };
  if (reviewSession && !canReview()) return false;
  const known = confirm ? host.state.account.account : null, documents = host.state.account?.documents || {}, controller = new AbortController(), { signal } = controller;
  const mail = host.state.config?.accounts?.email !== false, prefs = host.localPreferences, versions = `${documents.terms || ""}|${documents.privacy || ""}`;
  // 12-09 「注册必须使用邮箱+用户名」: one way to sign up (address, name, password); sign in by address.
  const waysOf = view => view === "register" ? [["register", "注册"]]
    : [!mail || known && !known.email ? null : ["code", "邮箱验证码"], known && !known.has_password ? null : ["password", "邮箱密码"]].filter(Boolean);
  // An account from before 12-09 with only a name still confirms with that name.
  const byName = Boolean(known && !known.email);
  let view = !confirm && mode === "register" ? "register" : "sign-in", way = waysOf(view)[0]?.[0] || "recovery", challenge = "", timer = 0, busy = false, done = false;

  const email = h("input", { type: "email", autocomplete: "email", inputMode: "email", maxLength: 254, placeholder: "邮箱", "aria-label": "邮箱", value: known?.email || "", readOnly: Boolean(known) });
  const sendCode = h("button.link", { type: "button", onclick: () => void send() }, "重新获取");
  const code = h("input", { inputMode: "numeric", autocomplete: "one-time-code", maxLength: 6, pattern: "[0-9]{6}", placeholder: "输入 6 位数字", "aria-label": "6 位验证码" });
  const name = h("input", { autocomplete: byName ? "username" : "nickname", maxLength: 64, placeholder: "用户名", "aria-label": "用户名", value: byName ? known.username || "" : "", readOnly: byName });
  const password = h("input", { type: "password", maxLength: 128, placeholder: "密码", "aria-label": "密码" });
  const again = h("input", { type: "password", autocomplete: "new-password", maxLength: 128, placeholder: "再输一次密码", "aria-label": "再输一次密码" });
  const recovery = h("input", { autocomplete: "off", maxLength: 40, placeholder: "恢复码，例如 ABCD-EFGH-JKLM-NPQR", "aria-label": "恢复码", spellcheck: false });
  const agreed = h("input", { type: "checkbox", checked: prefs.getItem(AGREED) === versions });
  const sync = h("input", { type: "checkbox", checked: true });
  const remember = h("input", { type: "checkbox", checked: prefs.getItem(REMEMBER) !== "off" });
  const human = h("div.human", { hidden: true }), hint = h("p.note", { hidden: true, role: "status" }), error = h("p.error", { role: "alert" });
  const submit = h("button.btn.primary.lg", { type: "submit" });
  const passkey = passkeysReady(host) && (!known || known.passkeys) ? h("button.btn.lg", { type: "button", onclick: () => void run(async () => ({ method: "passkey", passkey: await askPasskey(host) })) }, icon("pass"), confirm ? "用通行密钥确认" : "用通行密钥登录") : null;
  const tabs = h("div.login-ways"), body = h("div.stack"), extra = h("div.login-ticks"), switcher = h("p.login-switch");
  const lost = h("button.link.small", { type: "button", onclick: () => { view = "recovery"; way = "recovery"; paint(); } }, "忘记密码？用恢复码登录");
  let step = 1, sentTo = "", cooldown = 0;
  const goTo = next => {
    if (busy) return;
    password.value = again.value = "";
    step = 1;
    view = next;
    way = waysOf(next).some(([key]) => key === way) ? way : waysOf(next)[0]?.[0] || "recovery";
    paint();
  };
  const back = h("button.link.small", { type: "button", onclick: () => { way = ""; goTo("sign-in"); } }, "返回登录");
  const field = (label, glyph, input) => h("label.named", {}, label, h("span.field", {}, icon(glyph), input));
  const isFirst = () => way === "register" && step === 1;
  const needsCode = () => way === "code" || isFirst();
  const changeAddress = () => {
    if (busy) return;
    challenge = sentTo = code.value = password.value = again.value = "";
    clearInterval(timer);
    hint.hidden = true;
    step = 1;
    paint();
  };
  const edit = () => !known && h("button.link", { onclick: changeAddress }, "更换邮箱");
  const address = () => h("div.verified-mail", {}, icon(step === 2 ? "check" : "mail"), h("span", {}, sentTo), edit());
  const steps = () => h("ol.login-steps", { "aria-label": "注册进度" },
    ["验证邮箱", "设置账号"].map((title, i) => h("li", { "aria-current": step === i + 1 ? "step" : null },
      h("i", {}, step > i + 1 ? icon("check") : i + 1), title)));
  function mailHelp(banner) {
    const result = h("p", {role:"status"});
    const check = h("button.link", {onclick: async () => {
      check.disabled = true;
      try {
        const config = await host.api("/config", {headers:{}, timeoutMs:5000, signal, cache:"no-store"});
        if (!config.local_connected || signal.aborted) return;
        host.state.config.local_mail = config.local_mail;
        if (banner) banner.textContent = deliveryText(config.local_mail);
        result.textContent = {
          ready: "已读取发件箱配置。检查不会发信，是否投递成功以实际收件为准。",
          problem: "发信失败，请检查服务器、SSL 端口和授权码，再重新保存。",
          locked: "无法读取发件箱，请使用当前 Windows 用户重新配置。",
          test: "尚未配置发件箱，只能使用测试邮箱。",
        }[config.local_mail] || "暂时查不到发件箱状态。";
      } catch { result.textContent = "暂时查不到发件箱状态。"; }
      finally { check.disabled = false; }
    }}, "检查发件箱状态");
    return h("details.local-mail", {}, h("summary", {}, challenge ? "没收到验证码？" : "如何收取真实邮件"),
      h("p", {}, challenge && "请先检查垃圾邮件和收件地址。", "在本机前瞻文件夹运行「配置发信邮箱.cmd」，填入发件邮箱的 SMTP 主机、SSL 端口和授权码。保存后可在这里检查。"),
      check, result);
  }
  const deliveryText = status => ({
    ready: "已配置发件箱，验证码将发到你的邮箱。",
    problem: "上次投递失败，请检查本机发件箱。",
    locked: "当前用户无法打开本机发件箱。",
  }[status] || "本机发件箱尚未配置。测试邮箱的验证码会显示在这里。");
  function deliveryNote() {
    const local = host.state.config?.local_mail;
    if (!host.state.config?.local_connected || !local || known) return null;
    const banner = h("p", {}, deliveryText(local));
    const test = h("button.link", { onclick: () => {
      if (busy) return;
      email.value = `snow-${crypto.getRandomValues(new Uint32Array(1))[0].toString(36)}@example.test`;
      email.focus();
    } }, "填入测试邮箱");
    return h("div.local-mail", {}, banner, test, mailHelp(banner));
  }
  const verification = () => challenge ? [address(), hint,
    h("div.auth-code", {}, h("label.named", {}, "邮箱验证码", h("span.field", {}, icon("key"), code)), sendCode),
    host.state.config.local_connected && !sentTo.toLowerCase().endsWith("@example.test") && mailHelp()]
    : [field("邮箱地址", "mail", email), deliveryNote()];
  const parts = {
    code: verification,
    password: () => [byName ? field("用户名", "user", name) : field("邮箱地址", "mail", email), field("登录密码", "key", password)],
    register: () => !mail ? [h("p.note.closed", {}, "网站现在发不了验证码，暂时不能注册。已经有账号的，可以用邮箱和密码登录。")]
      : [steps(), step === 1 ? verification() : [address(),
        field("用户名", "user", name), h("p.fine", {}, "只在界面上显示，可重名。登录请用邮箱，聊天里的称呼不变。"),
        field("设置密码", "key", password), field("确认密码", "key", again)]],
    recovery: () => [h("label.field", {}, icon("key"), recovery), h("p.fine", {}, "每个恢复码只能用一次。登录后可以在「账号与记录」里换一组新的。")] };

  function paint() {
    const ways = waysOf(view);
    tabs.replaceChildren(...(view !== "recovery" && ways.length > 1 ? [segmented("登录方式", ways, way, next => { if (!busy) { way = next; paint(); } })] : []));
    tabs.firstChild?.classList.add("full");
    body.replaceChildren(...parts[way]().flat().filter(Boolean));
    error.textContent = "";
    password.autocomplete = view === "register" ? "new-password" : "current-password";
    password.placeholder = view === "register" ? "密码，至少 8 位" : "密码";
    name.placeholder = view === "register" ? "用户名，最多 24 个字" : "用户名";
    submit.textContent = needsCode() && !challenge ? "获取验证码" : isFirst() ? "验证邮箱并继续" : confirm ? "确认" : view === "register" ? "注册" : "登录";
    if (!confirm) {
      box.dialog.querySelector("h2").textContent = view === "register" ? "注册账号" : view === "recovery" ? "用恢复码登录" : "登录";
      extra.replaceChildren(agreement(["terms", "privacy"], agreed), h("label.tick", {}, remember, h("span", {}, "记住本设备", h("small", {}, "30 天内在这台设备上不用再登录。公用电脑上别勾。"))));
      if (view === "register" && host.state.config?.accounts?.cloud_records) {
        extra.append(h("label.tick", {}, sync, h("span", {}, "注册后自动同步聊天记录", h("small", {}, "换设备登录也能接着聊。导入本机已有的记录前会再次确认。"))));
      }
      switcher.replaceChildren(...(view === "register" ? ["已经有账号了？", h("button.link", { type: "button", onclick: () => goTo("sign-in") }, "去登录")]
        : view === "sign-in" ? ["还没有账号？", h("button.link", { type: "button", onclick: () => goTo("register") }, "注册一个")] : [back]));
    }
    if (passkey) passkey.hidden = view !== "sign-in";
    lost.hidden = confirm || view !== "sign-in" || way !== "password";
    submit.hidden = view === "register" && !mail;
    extra.hidden = isFirst() || submit.hidden;
    box.body.scrollTop = 0;
    focusFirst();
  }
  const focusFirst = () => (needsCode() ? challenge ? code : known ? submit : email :
    way === "password" ? known ? password : email : way === "register" ? name : recovery).focus({ preventScroll: true });
  function countdown(until) {
    clearInterval(timer);
    const tick = () => {
      const left = Math.ceil((until - Date.now()) / 1000);
      sendCode.disabled = left > 0;
      sendCode.textContent = left > 0 ? `${left} 秒后重发` : "重新获取";
      if (left <= 0) clearInterval(timer);
    };
    tick();
    timer = setInterval(tick, 500);
  }
  const working = on => {
    busy = on;
    submit.disabled = on;
    for (const panel of [tabs, body, extra, switcher, lost]) panel.inert = on;
    if (passkey) passkey.disabled = on;
    form.setAttribute("aria-busy", String(on));
  };
  async function verified(action) {
    try { return await action(""); }
    catch (problem) {
      if (problem.message !== "turnstile_required") throw problem;
      return action(await humanToken(host, human, "account", signal));
    }
  }
  async function send() {
    if (busy || (sentTo && Date.now() < cooldown)) return;
    error.textContent = "";
    if (!/^\S+@\S+\.\S+$/.test(email.value.trim())) { error.textContent = PROBLEMS.email_invalid; return email.focus(); }
    const target = email.value.trim();
    working(true);
    try {
      const reply = await verified(token => host.v2("/account/code", { method: "POST", signal, body: JSON.stringify({ email: target, purpose: "sign_in", turnstile_token: token }) }));
      if (signal.aborted) return;
      challenge = reply.challenge_id;
      sentTo = target;
      code.value = "";
      countdown(cooldown = Date.now() + reply.resend_after_ms);
      hint.hidden = false;
      hint.textContent = reply.preview_code ? `本机预览不发邮件，验证码是 ${reply.preview_code}` : "已提交发信请求，请查收邮件。验证码 10 分钟内有效。";
      paint();
    } catch (problem) { if (problem.name !== "AbortError") error.textContent = accountProblem(host, problem); }
    finally { working(false); if (!signal.aborted && challenge) code.focus(); }
  }
  async function verifyAddress() {
    working(true);
    error.textContent = "";
    try {
      const reply = await verified(token => host.v2("/account/check-registration", { method: "POST", signal,
        body: JSON.stringify({ email: sentTo, challenge_id: challenge, code: code.value, turnstile_token: token }) }));
      if (signal.aborted) return;
      if (reply.available === true) step = 2;
      else { view = "sign-in"; way = "code"; }
      paint();
      if (way === "code") error.textContent = PROBLEMS.email_taken;
    } catch (problem) {
      if (problem.name !== "AbortError") error.textContent = accountProblem(host, problem);
    } finally { working(false); if (!signal.aborted) focusFirst(); }
  }
  async function run(prove) {
    if (busy) return;
    error.textContent = "";
    if (!confirm && !agreed.checked) { error.textContent = "请先阅读并勾选同意《用户协议》和《隐私政策》。"; return agreed.focus(); }
    working(true);
    let finishLogin;
    try {
      const proof = await prove(), registering = view === "register", path = registering ? "/account/register" : "/account/sign-in";
      if (!confirm) {
        host.state.changingAccount += 1;
        host.state.accountReady = new Promise(resolve => { finishLogin = resolve; });
      }
      const accepted = confirm ? {} : { terms: documents.terms, privacy: documents.privacy };
      if (reviewSession && !canReview()) throw Error("record_session_changed");
      const started = Date.now();
      const reply = await verified(token => host.v2(reviewSession ? "/account/review-unlock" : path, { method: "POST", signal,
        ...(reviewSession && { headers: { "X-Snow-Record-Session": reviewSession }, cache: "no-store", redirect: "error" }),
        body: JSON.stringify({ ...proof, accepted, ...(clientDevice(host) || { platform: "web", device: deviceName() }), turnstile_token: token,
        ...(confirm ? { confirm: true } : { remember: remember.checked }) }) }));
      if (reviewSession && (signal.aborted || !box.dialog.open || !canReview())) return;
      done = reviewSession ? { ticket: reply.ticket, deadline: started + reply.valid_ms } : true;
      if (!confirm) { prefs.setItem(AGREED, versions); prefs.setItem(REMEMBER, remember.checked ? "on" : "off"); }
      box.close();
      if (confirm) return;
      if (reply.recovery_codes) await showRecoveryCodes(reply.recovery_codes);
      await welcome(host, reply.created, registering && sync.checked);
    } catch (problem) {
      if (problem.name === "AbortError" || problem.name === "NotAllowedError") return;
      // The code proved the address but there is no account yet: finish signing up with the same code.
      if (problem.message === "email_unregistered" && !confirm) { view = way = "register"; step = 2; paint(); error.textContent = PROBLEMS.email_unregistered; return; }
      // Already registered: the code was not used up, so signing in with it is one click.
      if (problem.message === "email_taken" && !confirm) { view = "sign-in"; step = 1; way = mail && challenge ? "code" : "password"; paint(); error.textContent = PROBLEMS.email_taken; return; }
      if (way === "register" && ["code_expired", "code_wrong"].includes(problem.message)) {
        step = 1;
        password.value = again.value = "";
        paint();
      }
      error.textContent = accountProblem(host, problem);
    } finally {
      if (finishLogin) {
        host.state.changingAccount -= 1;
        finishLogin();
        if (!host.state.changingAccount) host.state.accountReady = null;
      }
      working(false);
    }
  }
  const form = h("form.stack.login-form", { id: "login-form", noValidate: true, onsubmit: event => {
    event.preventDefault();
    if (busy) return;
    if (needsCode() && !challenge) return void send();
    if (needsCode() && !/^\d{6}$/.test(code.value)) { error.textContent = "请填写邮件中的 6 位验证码。"; return code.focus(); }
    if (isFirst()) return void verifyAddress();
    void run(async () => {
      if (way === "code") { if (!challenge) throw Error("challenge_expired"); return { method: "code", challenge_id: challenge, code: code.value.trim() }; }
      if (way === "recovery") return { method: "recovery", recovery_code: recovery.value.trim() };
      if (way === "register") {
        if (mail && !challenge) throw Error("code_missing");
        if (!name.value.trim()) throw Error("username_invalid");
        if (password.value.length < 8) throw Error("password_length");
        if (again.value !== password.value) throw Error("password_mismatch");
        return { email: sentTo, username: name.value.trim(), password: password.value, challenge_id: challenge, code: code.value.trim() };
      }
      if (password.value.length < 8) throw Error("password_length");
      return { method: "password", ...(byName ? { username: name.value.trim() } : { email: email.value.trim() }), password: password.value };
    });
  } }, host.state.config?.offline_preview && h("p.note", {}, "这是独立的本机环境。请用虚构邮箱和测试密码，验证码会直接显示在这里。"),
  tabs, body, confirm ? null : extra, human, error, submit, passkey, h("div.login-more", {}, lost), confirm ? null : switcher);
  let box;
  let stopReview;
  const clearReviewProof = () => {
    password.value = again.value = code.value = recovery.value = challenge = "";
  };
  const cancelReview = () => {
    // A native close event may run a frame after the account has changed.
    clearReviewProof();
    controller.abort();
    done = false;
    if (box.dialog.open) box.close();
  };
  const closed = new Promise(resolve => {
    box = sheet({ title: confirm ? "再确认一次是你" : "登录", note: why || (confirm ? "重要操作前要确认一次，15 分钟内不再问。" : ""), className: "login", stack: true, body: [form],
      onclose: () => {
        clearInterval(timer); controller.abort();
        if (reviewSession) {
          stopReview?.();
          window.removeEventListener("pagehide", cancelReview);
          clearReviewProof();
        }
        resolve(done);
      } });
  });
  if (reviewSession) {
    stopReview = host.on("account-changed", () => { if (!canReview()) cancelReview(); });
    window.addEventListener("pagehide", cancelReview);
  }
  code.addEventListener("input", () => { code.value = code.value.replace(/\D/g, ""); });
  email.addEventListener("input", () => {
    if (challenge && sentTo !== email.value.trim()) { challenge = sentTo = code.value = ""; hint.hidden = true; clearInterval(timer); }
  });
  paint();
  return closed;
}

/** Run an action that may need a fresh proof of identity. Resolves undefined when the visitor gives up. */
export async function confirmed(host, action, why) {
  try { return await action(); }
  catch (problem) {
    if (problem.message !== "confirmation_required") throw problem;
    return await openLogin(host, { confirm: true, why }) ? action() : undefined;
  }
}

async function welcome(host, created, autoSync = false) {
  const kept = host.configured() && !host.state.credential.startsWith(host.constants.ACCOUNT_LINE) && host.state.credential !== host.constants.LOCAL_DEMO_SESSION;
  if (!await host.loadAccount({ signedIn: true, autoSync: created && autoSync })) return;
  // A new account keeps this browser's identity. An existing one brings its own, and the line opened before does not fit it.
  const said = created ? "注册好了，欢迎。" : "登录好了。";
  if (kept && !created && !host.state.account?.line) { host.clearCredential(); toast(`${said}线路要重新接通一次。`); } else toast(said);
  // An existing account which disabled sync must not be silently opted back in.
  if (!host.state.account?.records?.enabled && !(created && autoSync)) return;
  const { offerRecords } = await loadOptionalModule("/ui/cloud.js");
  try { await offerRecords(host, { registering: created && autoSync }); }
  catch { toast("登录成功，自动同步未完成。请在账号与记录里重试。"); }
}
