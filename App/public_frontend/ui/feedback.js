// 反馈。要不要带上对话由用户决定，带什么先给用户看。
import { h, sheet, toast, loadStyles } from "/ui/dom.js";
import { humanToken } from "/ui/turnstile.js";

/** The one exchange this report is about: the chosen line, or the last thing that happened. */
function exchange(host, messageId) {
  const thread = host.currentThread() || { messages: [] }, channel = thread.channel || "text";
  const here = thread.messages.filter(message => message.communicationChannel === channel && (!thread.conversationSegmentId || message.conversationSegmentId === thread.conversationSegmentId));
  const asked = [...here].reverse().find(message => message.role === "user");
  const target = thread.messages.find(message => message.id === messageId) || (asked?.status === "failed" ? asked : [...here].reverse().find(message => message.role === "assistant") || asked) || null;
  const before = target ? thread.messages.slice(0, thread.messages.indexOf(target)) : thread.messages;
  const question = target?.role === "user" ? target : target?.source === "presence_arrival" ? {} : [...before].reverse().find(message => message.role === "user"
    && message.communicationChannel === target?.communicationChannel && message.conversationSegmentId === target?.conversationSegmentId && (!target?.requestId || message.requestId === target.requestId)) || {};
  const blocks = message => host.wireBlocks(host.normalizeBlocks(message.contentBlocks, message.communicationChannel || channel, message.content || ""));
  return { channel, target, question, requestId: target?.requestId || question.requestId || null, asked: blocks(question), answered: target?.role === "assistant" ? blocks(target) : [],
    errorCode: target?.errorCode || question.errorCode || "", errorStage: target?.errorStage || question.errorStage || "" };
}
const spoken = blocks => blocks.map(item => item.text || `〔${item.caption || "表情"}〕`).join("\n");

/** Local notes contain only the visitor's own writing, even when opened from a message. */
async function localNote() {
  const { fileStamp, saveFile } = await import("/ui/parts.js");
  const text = h("textarea", { rows: 6, maxLength: 4000, "aria-label": "反馈",
    placeholder: "在哪个页面？做了什么？希望怎样改？" });
  const count = h("small", {}, "0 / 4000");
  const save = h("button.btn.primary", { disabled: true, onclick: async () => {
    if (!text.value.trim()) return;
    try {
      const result = await saveFile(new Blob([text.value], { type: "text/plain;charset=utf-8" }), `小吉终端-反馈-${fileStamp()}.txt`);
      if (!result) return;
      box.close();
      toast(result === "saved" ? "已保存反馈。" : "已请求下载反馈，请查看浏览器的下载记录。");
    } catch { toast("无法下载，请先复制笔记。"); }
  } }, "保存到本机");
  text.oninput = () => {
    save.disabled = !text.value.trim();
    count.textContent = `${text.value.length} / 4000`;
  };
  const box = sheet({ title: "写反馈", note: "只下载你写的文字，不附带对话或账号，也不会发送。关闭后不保留草稿。",
    body: [h("label.field.area", {}, text), count], foot: [h("button.btn", { onclick: () => box.close() }, "取消"), save] });
  text.focus({ preventScroll: true });
}

export async function openFeedback(host, messageId = "") {
  await loadStyles("/ui/forms.css");
  if (host.state.config?.offline_preview) return localNote();
  const local = Boolean(host.state.config?.local_connected);
  const { state } = host, about = exchange(host, messageId), controller = new AbortController();
  const text = h("textarea", { rows: 4, maxLength: 1000, required: true, placeholder: "哪里不对，或者想要什么", "aria-label": "反馈内容" });
  const qq = h("input", { inputMode: "numeric", maxLength: 12, autocomplete: "off", placeholder: "联系方式（选填）· QQ 号", "aria-label": "联系方式（选填），QQ 号" });
  const context = h("input", { type: "checkbox", checked: !local && Boolean(about.target) });
  const shown = h("pre.quoted", { hidden: !context.checked }, [["我", spoken(about.asked)], ["她", spoken(about.answered)]].filter(([, line]) => line).map(([who, line]) => `${who}：${line}`).join("\n\n"));
  const human = h("div.human", { hidden: true }), error = h("p.error", { role: "alert" }), submit = h("button.btn.primary", { type: "submit" }, "提交");
  const form = h("form", { id: "feedback-form", className: "stack", noValidate: true }, h("label.field.area", {}, text), h("label.field", {}, qq),
    about.target && h("label.tick", {}, context, h("span", {}, h("b", {}, "带上这一问一答"), h("small", {}, "方便查原因。不勾选就只发你写的内容。"))), about.target && shown, human, error);
  context.onchange = () => { shown.hidden = !context.checked; };
  submit.setAttribute("form", form.id);
  form.onsubmit = async event => {
    event.preventDefault();
    if (submit.disabled) return;
    if (text.value.trim().length < 2) { error.textContent = "写一句话说说情况。"; return void text.focus(); }
    if (!/^(\d{5,12})?$/.test(qq.value.trim())) { error.textContent = "请填写 5 到 12 位数字的 QQ 号，或清空此项。"; return void qq.focus(); }
    submit.disabled = true;
    submit.textContent = "正在提交……";
    error.textContent = "";
    try {
      const token = local ? "" : await humanToken(host, human, "feedback", controller.signal);
      const attached = context.checked && about.target ? { chat_request_id: about.requestId, character_id: state.selected || "", provider: state.provider || "", model: state.model || "",
        user_message: about.question.content || "", assistant_answer: spoken(about.answered.filter(item => item.type !== "action")), user_content_blocks: about.asked, assistant_content_blocks: about.answered,
        error_code: about.errorCode, error_stage: about.errorStage } : {};
      const reply = await host.api("/feedback", { method: "POST", timeoutMs: 20000, body: JSON.stringify({ request_id: host.newId(), body: text.value, qq: qq.value.trim(), turnstile_token: token,
        include_conversation_context: Boolean(context.checked && about.target), request_stage: about.target?.communicationChannel || about.channel, ui_surface: "immersive-web", ...attached }) });
      box.close();
      toast(`${local ? "已存入本机反馈箱" : "收到了，谢谢"}。编号 ${reply.feedback_code}`);
    } catch (problem) {
      if (problem.name !== "AbortError") error.textContent = problem.message === "request_timeout" ? "没等到回应，不确定有没有送到，请稍后再试。" : host.displayError(problem);
    } finally { submit.disabled = false; submit.textContent = "提交"; }
  };
  const box = sheet({ title: "反馈", note: local ? "提交到本机反馈箱，不会发送到线上。勾选后才附带这段对话。" : "不会把你的 API Key 带上。", body: [form], foot: [submit], onclose: () => controller.abort() });
  text.focus({ preventScroll: true });
}
