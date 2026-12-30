import { ask, h, icon, loadStyles, sheet, toast } from "/ui/dom.js";
import { imageAccept, photoPacket, photoSupport, pictureSize } from "/modules/chat-image.mjs";

export const imageProblems = {
  image_invalid: "这张图无法读取，请换一张静态 JPEG、PNG 或 WebP 图片。",
  image_animated: "请先把动图保存为单张静态图片。",
  image_too_large: "请选择 12 MiB 以内、最长边不超过 8192 像素、总像素不超过 2400 万的图片。",
  image_consent_required: "请先确认图片发送范围和费用。",
  image_input_unverified: "这条线路的识图能力还未核验或已过期。请重新验证后再选图。",
  image_input_unsupported: "当前线路或型号不支持识图，仍可发送文字。",
  image_pick_required: "没有保存原图。请重新选图并确认费用后再发。",
  image_busy: "当前识图请求较多。请稍后再试，图片还未送到模型。",
  image_check_failed: "模型没能认出示例图，请核对线路和型号。验证可能已产生费用。",
  image_check_uncertain: "验证结果还不确定。请先查询上次结果，期间不要重复验证。"
};

const line = host => {
  const { provider, model, account, credential } = host.state;
  return { provider, model, session:account?.session_id || "guest", credential };
};
const unchanged = (a, b) => a.session===b.session && a.provider===b.provider &&
  a.model===b.model && a.credential===b.credential;
const sender = host => host.state.config.providers.find(item=>item.provider_id===host.state.provider)?.display_name ||
  (host.state.provider === host.constants.RELAY_PROVIDER ? "自定义兼容线路" : host.state.provider);
const notices = new WeakMap();
const checking = new WeakSet();
const verified = host => {
  const receipt = notices.get(host);
  return receipt && receipt.until > Date.now() && unchanged(receipt, line(host));
};
async function verificationKey(chosen) {
  const data = new TextEncoder().encode(JSON.stringify(chosen));
  const token = await crypto.subtle.digest("SHA-256",data);
  return "project-snow-public:check-image:" + Array.from(new Uint8Array(token), n=>n.toString(16).padStart(2,"0")).join("");
}

// The optional check has its own payment and recovery. Never pick or inspect
// the player's file as part of capability discovery.
async function checkLine(host) {
  if (checking.has(host)) return;
  const chosen = line(host);
  const current = () => unchanged(chosen,line(host)) && !host.state.changingAccount;
  const {provider,model,session,credential} = chosen;
  checking.add(host);
  let key, sent = false, recovered = false;
  try {
    key = await verificationKey(chosen);
    const old = host.tabPreferences.getItem(key);
    if (!current()) return;
    recovered = !!old;
    if (!await ask(old ? { title:"核对识图验证", note:"上次没有确认结果。只查询原来的请求，不会再次调用模型。",
      action:"查询原结果" } : { title:"用示例图验证识图？",
      note:`${sender(host)} · ${model} 尚未核验。将向当前线路发送一张系统生成的测试图，最多调用一次模型，可能产生费用。不会读取你的相册。`,
      action:"确认费用并验证" }) || !current()) return;
    const request_id = old || host.newId();
    if (!old) host.tabPreferences.setItem(key,request_id);
    sent = true;
    const result = await host.v2("/chat/image/check", { method:"POST", timeoutMs:65000, redirect:"error",
      headers:{"X-Snow-Record-Session":session, ...(old && {"X-Snow-Recovery-Only":"1"})},
      body:JSON.stringify({request_id,provider,model,...(!old && {credential,confirm_charge:true})}) });
    if (!current()) return;
    if (!result?.supported || !Number.isFinite(result.expires_in) ||
        (result.request_id!==request_id && !result.idempotent_replay)) throw Error("image_check_uncertain");
    host.tabPreferences.removeItem(key);
    if (result.expires_in <= 0) return toast("验证已过期。再次验证需要重新确认费用。");
    notices.set(host, {...chosen, until:Date.now()+Math.min(result.expires_in,600)*1000});
    toast("这条线路已通过识图验证。再点图片按钮就能选图。");
  } catch (error) {
    if (!current()) return;
    const code = error.message;
    if (sent && ["request_in_progress","image_check_uncertain"].includes(code) &&
        /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(error.requestId || "")) {
      host.tabPreferences.setItem(key,error.requestId);
    }
    if (recovered && ["request_result_unavailable","image_check_uncertain"].includes(code)) {
      if (await ask({title:"没能确认上次验证", note:"上次可能已计费。请在服务商处核对后再清除这条待查记录。清除不会发出新请求。",
        action:"已核对，清除记录", cancel:"保留待查"}) && current()) host.tabPreferences.removeItem(key);
      return;
    }
    if (sent && ["image_check_failed","image_input_unsupported","image_consent_required","credential_invalid",
      "line_expired","rate_limit_exceeded","provider_credential_rejected"].includes(code)) host.tabPreferences.removeItem(key);
    toast(imageProblems[code] || (sent ? imageProblems.image_check_uncertain : "浏览器无法安全地记录验证结果。"));
  } finally { checking.delete(host); }
}

export function photoComposer(host,{form, input, scope, changed, group=false}) {
  void loadStyles("/ui/chat-image.css").catch(() => {});
  const file = h("input",{type:"file",accept:imageAccept,hidden:true,"aria-label":"选择一张图片"});
  const button = h("button.cbtn.photo-input",{title:"发送图片","aria-label":"发送图片",hidden:true},icon("photo"));
  const preview = h("img",{alt:"已选择的图片",decoding:"async"});
  const hint = h("small");
  const mini = h("img",{alt:"",decoding:"async"});
  button.append(mini);
  const clear = h("button.ib",{"aria-label":"移除图片",onclick:()=>{ reset(); changed(); }},icon("x"));
  function inspect() {
    if (!picked || zoom || confirming) return;
    zoom = sheet({title:"图片预览",className:"picture-sheet",body:[h("img",{alt:"图片预览",src:picked.src})],
      foot:[h("button.btn",{onclick:()=>{reset();changed();}},"移除图片"),
        h("button.btn.primary",{onclick:()=>zoom.close()},"返回")],onclose:()=>{zoom=null;}});
  }
  const strip = h("div.photo-preview", {hidden:true,role:"group","aria-label":"待发送图片"},
    h("button.photo-expand",{"aria-label":"预览图片",onclick:inspect},preview),
    h("div",{},h("b",{},"仅在本机预览"),hint),clear);
  const row = input.closest(".composer-row");
  row.before(strip, file);
  input.before(button);
  let picked=null, choosing=null, serial=0, confirming=false, zoom=null, loading=false;
  const snapshot = () => JSON.stringify(scope()?.stamp || null);
  const same = item => !!item && !host.state.changingAccount && item.stamp===snapshot() &&
    unchanged(item.line,line(host)) && item.epoch===host.state.historyEpoch;
  const support = () => photoSupport(host.state,group);
  const ready = () => support()==="ready" || (support()==="check" && verified(host));
  function reset() {
    serial++;
    choosing=null;
    loading=false;
    file.value="";
    strip.hidden=true;
    zoom?.close();
    preview.removeAttribute("src");
    mini.removeAttribute("src");
    button.classList.remove("has-picture");
    if (picked) URL.revokeObjectURL(picked.src);
    picked=null;
  }
  function update(disabled=false) {
    if ((picked && !same(picked)) || (choosing && !same(choosing))) {
      reset();
      toast("会话或线路已变化，已移除待发图片。");
    }
    const visible = support() !== "hidden";
    button.hidden = !visible;
    form.classList.toggle("photos-available",visible);
    button.disabled = disabled || confirming || loading;
    clear.disabled = confirming;
    button.title = picked ? "查看或移除图片" : "发送图片";
    button.setAttribute("aria-label",button.title);
  }
  button.onclick = () => {
    if (button.disabled || !scope()) return;
    if (picked) return inspect();
    if (!host.configured()) return void host.openConnect();
    if (support()==="check" && !verified(host)) return void checkLine(host);
    if (!ready()) return toast(imageProblems.image_input_unsupported);
    choosing = {line:line(host),epoch:host.state.historyEpoch,stamp:snapshot()};
    file.value="";
    file.click();
  };
  file.onchange = async () => {
    const selection=choosing, candidate=file.files?.[0], ticket=++serial;
    if (!candidate || file.files.length!==1 || !same(selection)) return;
    file.value="";
    loading=true; changed();
    let src;
    try {
      await pictureSize(candidate);
      if (ticket!==serial || !same(selection)) return;
      src = URL.createObjectURL(candidate);
      const thumbnail = new Image();
      thumbnail.src=src;
      await thumbnail.decode();
      if (ticket!==serial || !same(selection)) return;
      reset();
      picked = {...selection,file:candidate,src};
      preview.src=src;
      mini.src=src;
      button.classList.add("has-picture");
      src=null;
      hint.textContent=thumbnail.naturalWidth+" × "+thumbnail.naturalHeight+" · 仅发送一次";
      strip.hidden=false;
    } catch (error) {
      if (ticket===serial) toast(imageProblems[error.message] || imageProblems.image_invalid);
    } finally {
      if (src) URL.revokeObjectURL(src);
      if (ticket===serial) { loading=false; choosing=null; }
      changed();
    }
  };
  async function approve() {
    const item = picked, audience = scope();
    if (!same(item) || !audience || loading || confirming) return null;
    if (!ready()) { toast(imageProblems.image_input_unverified); return null; }
    if (navigator.onLine === false) { toast("离线中，图片仍在本机。"); return null; }
    confirming=true;
    changed();
    try {
      const confirmed = await ask({title:"发送这张图片？",
        note:`发送到${audience.label}。小吉终端会接收原图，去除定位等元数据后，把图片和本轮对话交给 ${sender(host)} · ${item.line.model}，可能产生费用。`+
          (item.line.provider===host.constants.RELAY_PROVIDER?"中转站可能再次转发，图片保留规则由对方决定。":"")+
          (group?"图片最多送模一次，各角色发言按实际调用计算。":"")+"原图不存入聊天记录，回复文字会保留。请勿发送隐私资料。",
        action:"确认费用并发送"});
      if (!confirmed || picked!==item || !same(item) || !ready() || !host.configured()) return null;
      let spent=false;
      const valid = () => !spent && same(item) && ready();
      return { valid, rejected(detail) {
        if (!unchanged(item.line,line(host))) return;
        if (["image_input_unverified","image_check_uncertain","image_input_unsupported"].includes(detail?.code))
          notices.delete(host);
        const rid = detail?.check_request_id;
        if (!/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(rid || "")) return;
        void verificationKey(item.line).then(key=>{
          if (unchanged(item.line,line(host))) host.tabPreferences.setItem(key,rid);
        }).catch(()=>{});
      }, packet(route,json) {
        if (!valid()) throw Error("record_session_changed");
        spent=true;
        const packet=photoPacket(route,json,item.file);
        packet.headers["X-Snow-Record-Session"]=item.line.session;
        return packet;
      }};
    } finally { confirming=false; changed(); }
  }
  const discard=()=>{ if (picked || choosing) { reset(); changed(); } };
  const off = ["line-changed","account-changed","history-cleared","channel-changed","selected-changed","route-changed"]
    .map(event=>host.on(event,()=>{
      if (!verified(host)) notices.delete(host);
      if (event==="history-cleared" || (picked && !same(picked)) || (choosing && !same(choosing))) discard();
    }));
  window.addEventListener("pagehide", discard);
  const destroy=()=>{ reset(); off.forEach(stop=>stop()); window.removeEventListener("pagehide",discard); };
  return {update, reset, approve, destroy, present:()=>!!picked, busy:()=>loading || confirming,
    stamp:()=>picked ? serial : 0, open:()=>button.click()};
}
