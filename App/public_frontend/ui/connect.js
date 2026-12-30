// 欢迎卡，和两步接通线路。
import { h, icon, sheet, toast, segmented, loadStyles } from "/ui/dom.js";
import { ios } from "/modules/native-ios.mjs";
import { FIRST, KEEP, lineHelp, hostedPhone, initialTerm, localPhone, localPhoneReady, phoneLetters, validChatModel, listModels, openLine, providerName, useModel } from "/ui/line.js";

const KEY_PROBLEMS = { credential_invalid: "这次接通已经失效，请再试一次。", provider_credential_rejected: "这个 Key 没有通过。检查有没有复制完整、账户有没有余额。",
  hosted_stop_failed: "未确认原托管线路已停止后台使用。请在「通讯线路」查看后再换线路。" };

export async function openWelcome(host) {
  await loadStyles("/ui/forms.css");
  const seen = () => host.localPreferences.setItem(host.constants.WELCOME_KEY, "seen");
  // Three well-known faces, or the first three of the roster when they are missing.
  const wanted = ["702f4375675b", "a2ffc5b44d7f", "ca0144ccd81b"], roster = host.state.characters;
  const faces = wanted.map(id => host.characterById(id)).filter(Boolean), three = faces.length === 3 ? faces : roster.slice(0, 3);
  const fan = h("div.fan", { "aria-hidden": "true" });
  fan.innerHTML = three.map(character => host.polaroidMarkup(character)).join("");
  const box = sheet({ title: "欢迎来到小吉终端", className: "welcome", onclose: seen, stack: true, body: [fan,
    h("p.lead", {}, `和 ${roster.length} 位角色发消息、见面，或者把大家拉到一起小聚。`),
    h("ul.points", {},
      h("li", {}, icon("line"), "通讯线路用你自己的 AI 厂商账户，费用由厂商直接向你收取。"),
      h("li", {}, icon("shield"), host.state.config?.accounts?.enabled ? "不登录，记录只存在这台设备；登录后可以存到云端。" : "聊天记录只存在这台设备，可以随时导出。"),
      h("li", {}, icon("msg"), "她们会主动给你发消息，不想收可以关掉。"))],
  foot: [h("button.btn.primary.lg", { onclick: () => { box.close(); void openConnect(host); } }, "接通线路"), h("button.btn.lg", { onclick: () => box.close() }, "先随便看看"),
    h("a.link", { href: "/privacy/" }, "完整说明和隐私")] });
  // The greeting reads better under the pictures than above them.
  box.dialog.querySelector(".sheet-head > div").hidden = true;
  fan.after(h("h2.welcome-title", { "aria-hidden": "true" }, "欢迎来到小吉终端"));
}

export async function openConnect(host, { provider = "", relay = false } = {}) {
  await loadStyles("/ui/forms.css");
  const { state } = host, offered = host.configuredProviders().map(item => item.provider_id);
  const first = FIRST.filter(id => offered.includes(id)), rest = offered.filter(id => !first.includes(id));
  const relayOffered = state.config.providers.some(item => item.provider_id === host.constants.RELAY_PROVIDER), policy = host.retentionPolicy();
  const controller = new AbortController(), accounts = state.config.accounts?.enabled === true, signedIn = state.account?.signed_in === true;
  let chosen = provider || (offered.includes(state.provider) && state.credential !== host.constants.LOCAL_DEMO_SESSION ? state.provider : "") || first[0] || rest[0] || "";
  const openingSession = state.account?.session_id;
  const initial = initialTerm(policy, signedIn);
  let keep = initial, busy = false, opened = null;
  const sameSession = () => !state.changingAccount && state.account?.session_id === openingSession && (state.account?.signed_in === true) === signedIn;

  const providers = h("div.prov", { role: "radiogroup", "aria-label": "厂商" });
  let expanded = false;
  const more = h("button.link.small", { "aria-expanded": "false", onclick: () => { showAll(!expanded); if (expanded) providers.querySelector(`[data-id="${rest.find(id => id !== chosen) || rest[0]}"]`)?.focus(); } });
  const get = ios.available
    ? h("button.link.small", { onclick: () => lineHelp(host, chosen) }, "在哪找 Key")
    : h("a.link.small", { target: "_blank", rel: "noreferrer" });
  const key = h("input", { type: "password", autocomplete: "off", spellcheck: false, placeholder: "粘贴到这里", "aria-label": "API Key" });
  const reveal = h("button.ib.plain", { "aria-label": "显示 Key", onclick: () => { const open = key.type === "password"; key.type = open ? "text" : "password"; reveal.replaceChildren(icon(open ? "hide" : "eye")); } }, icon("eye"));
  const base = h("input", { type: "url", inputMode: "url", maxLength: 255, autocomplete: "off", spellcheck: false, placeholder: "https://api.example.com/v1", "aria-label": "中转站地址", value: relay ? state.relayBase : "" });
  const model = h("input", { maxLength: 400, autocomplete: "off", spellcheck: false, placeholder: "不填就自动用最新的聊天模型", "aria-label": "型号" });
  const selectModel = h("input", { type: "checkbox" });
  const caption = h("b");
  const access = phoneLetters(host) || (host.background && signedIn) ? h("p.note", { role: "status" }) : null;
  function explain() {
    if (!access) return;
    const local = KEEP.find(([id]) => id === keep)?.[1];
    const retained = state.credential.startsWith(host.constants.ACCOUNT_LINE) || state.account?.line;
    access.textContent = !signedIn ? "后台主动来信需要先登录。无需开启云记录。"
      : keep === "tab" ? "只这一次，后台任务无法恢复线路。" + (initial === "tab" ? "" : "如有需要，可勾选「记住」并保留本机保存。")
      : hosted.checked && host.background ? "账号托管不自动开启后台来信。服务可用时，可在「通讯线路」单独确认费用并开启。即使关掉应用，服务仍可生成来信。"
      : host.deviceLetters?.supports() && signedIn ? "本机凭证保存在钥匙串。可在「通讯线路」单独确认费用，允许系统唤醒时尝试生成来信。不会自动转成账号托管。"
      : !phoneLetters(host) ? "本机保存的线路只在应用打开时使用。后台来信需另行授权账号托管线路。"
      : hosted.checked && hostedPhone(host) ? "账号托管的后台使用默认关闭。接通后可在「设置 → 通讯线路」单独允许 2 小时，每封可能产生费用。取消托管勾选可选本机保存。"
      : hosted.checked ? "当前选的是账号托管，后台任务无法恢复。若想在锁屏后继续尝试来信，请保留「记住」并取消勾选「加密存到我的账号」。"
      : localPhone(host) ? localPhoneReady(host)
        ? "本机保存 " + local + "。要在后台生成来信，请在「我的 → 手机通知与来信」单独确认费用。授权最晚随本机线路到期，换线路、换型号或退出账号后需重新确认。"
        : "当前服务未开放本机后台来信。保存线路不会开启后台调用。"
      : "本机保存 " + local + "，来信许可最长 " + (keep === "30d" ? "7 天" : local) + "。后台不会续期，还需在「手机通知与应用更新」单独确认费用。";
    if (signedIn && !hosted.checked && retained) access.textContent += "改选不会删除已托管的 Key。要撤销托管，请在使用托管线路时先点「断开」。";
    if (!hosted.checked && (host.background || hostedPhone(host)) && state.credential.startsWith(host.constants.ACCOUNT_LINE)) access.textContent += "接通前会先停止托管线路的后台许可。";
  }
  const showTerm = () => {
    caption.textContent = "记住 " + KEEP.find(([id]) => id === (keep === "tab" ? initial : keep))[1];
    remember.checked = keep !== "tab";
    hosted.disabled = !signedIn || keep === "tab";
    if (hosted.disabled) hosted.checked = false;
    explain();
  };
  const remember = h("input", { type: "checkbox", onchange: () => { keep = remember.checked ? initial : "tab"; duration.show(keep); showTerm(); } });
  const duration = segmented("Key 保存多久", KEEP.filter(([id]) => id === "tab" || policy?.options.includes(id)), keep, next => { keep = next; showTerm(); });
  duration.classList.add("term-choice");
  const hosted = h("input", { type: "checkbox", checked: signedIn, "aria-describedby": "hosting-hint", onchange: explain });
  showTerm();
  const human = h("div.human", { hidden: true }), error = h("p.error", { role: "alert" });
  const submit = h("button.btn.primary.lg", { type: "submit" }, "接通");

  function showAll(open) {
    expanded = open;
    providers.replaceChildren(...[...first, ...rest.filter(id => open || id === chosen)].map(id => h("button", { role: "radio", dataset: { id }, "aria-checked": String(id === chosen), tabIndex: id === chosen ? 0 : -1, onclick: () => choose(id) },
      providerName(host, id), id === chosen && h("i", {}, icon("check")))));
    const hidden = rest.filter(id => id !== chosen);
    more.hidden = !hidden.length;
    more.setAttribute("aria-expanded", String(open));
    more.replaceChildren(open ? "收起" : `更多：${hidden.map(id => providerName(host, id)).join(" · ")}`, icon("down"));
  }
  function choose(id) {
    if (busy) return;
    chosen = id;
    if (opened) key.placeholder = "粘贴到这里";
    opened = null;
    model.value = "";
    const details = state.config.providers.find(item => item.provider_id === id), link = host.safeExternalUrl(details?.console_url);
    showAll(expanded);
    providers.querySelector(`[data-id="${id}"]`)?.focus({ preventScroll: true });
    get.hidden = ios.available ? !chosen : !link;
    if (link && !ios.available) { get.href = link; get.replaceChildren(`去${/^[A-Z]/i.test(providerName(host, id)) ? " " : ""}${providerName(host, id)}${/[a-z]$/i.test(providerName(host, id)) ? " " : ""}获取`, icon("go")); }
    caveat.textContent = details?.caveat || "";
    caveat.hidden = !details?.caveat;
  }
  providers.addEventListener("keydown", event => {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    const buttons = [...providers.children], at = buttons.indexOf(document.activeElement);
    choose(buttons[(at + step + buttons.length) % buttons.length].dataset.id);
  });

  const caveat = h("p.note", { hidden: true });
  let told = 0;
  const untell = () => { clearTimeout(told); hosting?.classList.remove("told"); };
  const hosting = !accounts ? null : h(signedIn ? "label.tick" : "label.tick.off", signedIn ? {} : { tabIndex: 0, onmouseleave: untell, onblur: untell,
    onclick: event => { event.preventDefault(); untell(); hosting.classList.add("told"); told = setTimeout(untell, 2500); } },
    hosted, h("span", {}, h("b", {}, "加密存到我的账号，换设备不用重填"),
      signedIn ? h("small", {}, "我同意", h("button.link", { onclick: event => { event.preventDefault(); void import("/ui/legal.js").then(module => module.openDocument("key_hosting")); } }, "《API Key 托管说明》")) : h("small", {}, "登录后可用")),
    signedIn ? null : h("span.hint", { id: "hosting-hint", role: "tooltip" }, "分析员，请先登录后再使用哦～"));
  const advanced = h("div.advanced", { hidden: !relay }, relay ? null : h("label.named", {}, "型号", h("span.field", {}, model)), h("div.named", {}, "Key 保存多久", duration),
    !relay && relayOffered ? h("button.btn.sm", { type: "button", onclick: () => { box.close(); void openConnect(host, { relay: true }); } }, "中转站") : null);
  const expand = h("button.link.small", { "aria-expanded": "false", onclick: () => { advanced.hidden = !advanced.hidden; expand.setAttribute("aria-expanded", String(!advanced.hidden)); } }, `高级：指定型号 · 保存多久${relayOffered ? " · 中转站" : ""}`, icon("down"));
  const step = (number, text, extra) => h("div.step", {}, h("i", {}, number), text, extra);
  const form = h("form", { id: "connect-form", className: "stack", noValidate: true },
    !relay && !host.configured() && h("p.note.line-needed", { role: "status" }, host.missingLine(),
      accounts && !signedIn && h("button.link", { onclick: () => {
        box.close();
        for (const dialog of document.querySelectorAll("dialog[open]"))
          if (dialog.classList.contains("activity-sheet") || dialog.querySelector(".play-people")) dialog.close();
        host.go("page", "account");
      } }, "请登录", icon("chev"))),
    !relay && host.subscription.enabled() && h("button.btn.codex-door", { type: "button", onclick: () => {
      box.close();
      void import("/ui/codex.js").then(module => module.openCodex(host));
    } }, "用 Codex 订阅连接", icon("chev")),
    relay ? [step("1", "中转站地址"), h("label.field", {}, base), h("p.note", {}, "填服务商提供的基础地址，例如 https://api.example.com/v1，无需再加 /chat/completions。你的 Key 和聊天内容会经过中转站，请只用信得过的服务。")]
      : [step("1", "选择厂商"), providers, more, caveat],
    step("2", "粘贴 API Key", relay ? null : get), h("label.field.key", {}, key, reveal), relay && h("label.named", {}, "型号", h("span.field", {}, model)), human, error,
    policy?.options.includes("7d") && h("label.tick", {}, remember, h("span", {}, caption, h("small", {}, "公用电脑请取消勾选"))), hosting, advanced, access,
    h("label.tick", {}, selectModel, h("span", {}, h("b", {}, "接通时自己选择模型"), h("small", {}, "未勾选时使用推荐的对话模型。",
      state.config?.proactive_messages?.enabled && "主动来信会调用一次模型，可能产生费用。可在设置里关闭。"))));
  const box = sheet({ title: "接通线路", note: "两步就好，费用由你自己的厂商账户承担。", className: "connect", stack: true, body: [form], foot: [submit, relay ? null : expand], onclose: () => controller.abort() });
  submit.setAttribute("form", form.id);
  if (relay) chosen = host.constants.RELAY_PROVIDER; else choose(chosen);
  (relay ? base : key).focus({ preventScroll: true });

  function working(on) {
    busy = on;
    key.readOnly = base.readOnly = remember.disabled = duration.inert = on;
    hosted.disabled = on || !signedIn || keep === "tab";
    submit.disabled = on;
    submit.textContent = on ? "正在接通……" : "接通";
    form.setAttribute("aria-busy", String(on));
  }
  function askForModel(models, text) {
    advanced.hidden = false;
    error.textContent = text;
    model.focus();
  }
  form.onsubmit = async event => {
    event.preventDefault();
    if (busy) return;
    const secret = key.value.trim(), address = relay ? base.value.trim() : "";
    const account = hosted.checked && signedIn && keep !== "tab";
    error.textContent = !chosen ? "现在没有可用的厂商，请稍后再来。" : relay && !address ? "先填中转站的地址。" : !secret && !opened ? "先把 API Key 粘贴进来。" : "";
    if (error.textContent) return void (relay && !address ? base : key).focus();
    // The credential was already issued before model selection. Cancelling the
    // picker keeps that exact choice available, never a Key to resubmit.
    if (!secret && (opened.keep !== keep || opened.account !== account || opened.address !== address ||
        opened.credential !== state.credential || state.credentialExpiresAt <= Date.now())) {
      error.textContent = "线路或保存方式已变更，请重新填写 API Key。原先保存的线路不会自动改成新的设置。";
      key.focus();
      return;
    }
    if (model.value.trim() && !validChatModel(model.value.trim())) {
      return askForModel([], "这个型号不支持普通对话，请选择语言模型。");
    }
    working(true);
    try {
      // Sign-in can expose the new account before its space is ready.
      if (state.changingAccount) await state.accountReady;
      if (!box.dialog.open || controller.signal.aborted) return;
      if (!sameSession()) throw Error("record_session_changed");
      if (!opened || secret) {
        const line = await openLine(host, { provider: chosen, key: secret, base: address, retention: keep, account, hosting: state.account?.documents?.key_hosting }, { signal: controller.signal, container: human });
        key.value = "";
        if (!sameSession()) throw Error("record_session_changed");
        opened = { credential: line.credential, keep, account, address };
        key.placeholder = "Key 已收到";
        host.setLine({ ...line, model: "" });
        explain();
      }
      let name = model.value.trim();
      if (selectModel.checked) {
        const { pickModel } = await import("/ui/model-picker.js");
        name = await pickModel(host);
        if (!name || !box.dialog.open || opened?.credential !== state.credential) return;
      }
      if (!name) {
        let found;
        try { found = await listModels(host, controller.signal); }
        catch (problem) {
          if (problem.name === "AbortError") throw problem;
          if (relay && problem.message === "provider_endpoint_unavailable") {
            return askForModel([], "这个地址没有模型目录。检查基础地址和 /v1，或填入已知可用的完整型号。");
          }
          if (problem.message !== "provider_model_discovery_failed") throw problem;
          return askForModel([], "这家没有给出型号列表，请填一个你账户能用的型号。");
        }
        name = found.default_model || "";
        if (!name) return askForModel(found.models, found.models.length
          ? "这些型号可能另收联网搜索费。请核对后勾选「接通时自己选择模型」，或手动填写普通聊天型号。"
          : "没法自动挑一个，请选你要用的型号。");
      }
      if (!box.dialog.open || controller.signal.aborted) return;
      if (!sameSession() || opened.credential !== state.credential) throw Error("record_session_changed");
      await useModel(host, name);
      if (state.account?.signed_in && opened.credential.startsWith(host.constants.ACCOUNT_LINE)) await host.loadAccount();
      host.localPreferences.setItem(host.constants.WELCOME_KEY, "seen");
      box.close();
      toast("已选好模型，去「消息」里聊一句，收到回复就能确认线路可用。", {untilCompose:true});
    } catch (problem) {
      if (problem.name === "AbortError") return;
      if (["provider_credential_rejected", "credential_invalid"].includes(problem.message)) { opened = null; host.clearCredential(); key.placeholder = "粘贴到这里"; key.focus(); }
      error.textContent = problem.message === "request_timeout" ? "等太久了，请再点一次。" : KEY_PROBLEMS[problem.message] || host.displayError(problem);
    } finally { working(false); }
  };
}
