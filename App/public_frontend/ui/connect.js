// 欢迎卡，和两步接通线路。
import { h, icon, sheet, toast, segmented, loadStyles } from "/ui/dom.js";
import { FIRST, KEEP, initialTerm, validChatModel, listModels, openLine, providerName, useModel } from "/ui/line.js";

const KEY_PROBLEMS = { credential_invalid: "这次接通已经失效，请再试一次。", provider_credential_rejected: "这个 Key 没有通过。检查有没有复制完整、账户有没有余额。" };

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

  const providers = h("div.prov", { role: "radiogroup", "aria-label": "厂商" });
  let expanded = false;
  const more = h("button.link.small", { "aria-expanded": "false", onclick: () => { showAll(!expanded); if (expanded) providers.querySelector(`[data-id="${rest.find(id => id !== chosen) || rest[0]}"]`)?.focus(); } });
  const get = h("a.link.small", { target: "_blank", rel: "noreferrer" });
  const key = h("input", { type: "password", autocomplete: "off", spellcheck: false, placeholder: "粘贴到这里", "aria-label": "API Key" });
  const reveal = h("button.ib.plain", { "aria-label": "显示 Key", onclick: () => { const open = key.type === "password"; key.type = open ? "text" : "password"; reveal.replaceChildren(icon(open ? "hide" : "eye")); } }, icon("eye"));
  const base = h("input", { type: "url", inputMode: "url", maxLength: 255, autocomplete: "off", spellcheck: false, placeholder: "https://api.example.com/v1", "aria-label": "中转站地址", value: relay ? state.relayBase : "" });
  const model = h("input", { maxLength: 200, autocomplete: "off", spellcheck: false, placeholder: "不填就自动用最新的聊天模型", "aria-label": "型号" });
  const selectModel = h("input", { type: "checkbox" });
  const caption = h("b");
  const showTerm = () => {
    caption.textContent = "记住 " + KEEP.find(([id]) => id === (keep === "tab" ? initial : keep))[1];
    remember.checked = keep !== "tab";
    hosted.disabled = !signedIn || keep === "tab";
    if (hosted.disabled) hosted.checked = false;
  };
  const remember = h("input", { type: "checkbox", onchange: () => { keep = remember.checked ? initial : "tab"; duration.show(keep); showTerm(); } });
  const duration = segmented("Key 保存多久", KEEP.filter(([id]) => id === "tab" || policy?.options.includes(id)), keep, next => { keep = next; showTerm(); });
  duration.classList.add("term-choice");
  const hosted = h("input", { type: "checkbox", checked: signedIn, "aria-describedby": "hosting-hint" });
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
    opened = null;
    model.value = "";
    const details = state.config.providers.find(item => item.provider_id === id), link = host.safeExternalUrl(details?.console_url);
    showAll(expanded);
    providers.querySelector(`[data-id="${id}"]`)?.focus({ preventScroll: true });
    get.hidden = !link;
    if (link) { get.href = link; get.replaceChildren(`去${/^[A-Z]/i.test(providerName(host, id)) ? " " : ""}${providerName(host, id)}${/[a-z]$/i.test(providerName(host, id)) ? " " : ""}获取`, icon("go")); }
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
    relay || !(relayOffered || host.subscription.enabled()) ? null : h("div.named", {}, "其他接入方式", h("div.others", {},
      relayOffered && h("button.btn.sm", { onclick: () => { box.close(); void openConnect(host, { relay: true }); } }, "中转站"),
      host.subscription.enabled() && h("button.btn.sm", { onclick: () => { box.close(); void import("/ui/codex.js").then(module => module.openCodex(host)); } }, "Codex 订阅"))));
  const expand = h("button.link.small", { "aria-expanded": "false", onclick: () => { advanced.hidden = !advanced.hidden; expand.setAttribute("aria-expanded", String(!advanced.hidden)); } }, `高级：指定型号 · 保存多久${relayOffered ? " · 中转站" : ""}`, icon("down"));
  const step = (number, text, extra) => h("div.step", {}, h("i", {}, number), text, extra);
  const form = h("form", { id: "connect-form", className: "stack", noValidate: true },
    !relay && !host.configured() && h("p.note.line-needed", { role: "status" }, host.missingLine(),
      accounts && !signedIn && h("button.link", { onclick: () => {
        box.close();
        for (const dialog of document.querySelectorAll("dialog.activity-sheet[open],dialog[open]:has(.play-people)")) dialog.close();
        host.go("page", "account");
      } }, "请登录", icon("chev"))),
    relay ? [step("1", "中转站地址"), h("label.field", {}, base), h("p.note", {}, "中转站是别人开的服务，你的 Key 和聊天内容都会经过它，请只用信得过的。")]
      : [step("1", "选择厂商"), providers, more, caveat],
    step("2", "粘贴 API Key", relay ? null : get), h("label.field.key", {}, key, reveal), relay && h("label.named", {}, "型号", h("span.field", {}, model)), human, error,
    policy?.options.includes("7d") && h("label.tick", {}, remember, h("span", {}, caption, h("small", {}, "公用电脑请取消勾选"))), hosting, advanced,
    h("label.tick", {}, selectModel, h("span", {}, h("b", {}, "接通时自己选择模型"), h("small", {}, "未勾选时使用推荐的对话模型。",
      state.config?.proactive_messages?.enabled && "主动来信会调用一次模型，可能产生费用。可在设置里关闭。"))));
  const box = sheet({ title: "接通线路", note: "两步就好，费用由你自己的厂商账户承担。", className: "connect", stack: true, body: [form], foot: [submit, relay ? null : expand], onclose: () => controller.abort() });
  submit.setAttribute("form", form.id);
  if (relay) chosen = host.constants.RELAY_PROVIDER; else choose(chosen);
  (relay ? base : key).focus({ preventScroll: true });

  function working(on) {
    busy = on;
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
    error.textContent = !chosen ? "现在没有可用的厂商，请稍后再来。" : relay && !address ? "先填中转站的地址。" : !secret && !opened ? "先把 API Key 粘贴进来。" : "";
    if (error.textContent) return void (relay && !address ? base : key).focus();
    if (model.value.trim() && !validChatModel(model.value.trim())) {
      return askForModel([], "这个型号不支持普通对话，请选择语言模型。");
    }
    working(true);
    try {
      if (!opened || secret) {
        const account = hosted.checked && signedIn && keep !== "tab";
        if (signedIn && state.account?.session_id !== openingSession) throw Error("record_session_changed");
        opened = await openLine(host, { provider: chosen, key: secret, base: address, retention: keep, account, hosting: state.account?.documents?.key_hosting }, { signal: controller.signal, container: human });
        key.value = "";
        key.placeholder = "Key 已收到";
        host.setLine({ ...opened, model: "" });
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
          if (problem.name === "AbortError" || problem.message !== "provider_model_discovery_failed") throw problem;
          return askForModel([], "这家没有给出型号列表，请填一个你账户能用的型号。");
        }
        name = found.default_model || "";
        if (!name) return askForModel(found.models, "没法自动挑一个，请选你要用的型号。");
      }
      await useModel(host, name);
      if (state.account?.signed_in && opened.credential.startsWith(host.constants.ACCOUNT_LINE)) await host.loadAccount();
      host.localPreferences.setItem(host.constants.WELCOME_KEY, "seen");
      box.close();
      toast("线路接通了，去找她们聊聊吧");
    } catch (problem) {
      if (problem.name === "AbortError") return;
      if (["provider_credential_rejected", "credential_invalid"].includes(problem.message)) { opened = null; host.clearCredential(); key.placeholder = "粘贴到这里"; key.focus(); }
      error.textContent = problem.message === "request_timeout" ? "等太久了，请再点一次。" : KEY_PROBLEMS[problem.message] || host.displayError(problem);
    } finally { working(false); }
  };
}
