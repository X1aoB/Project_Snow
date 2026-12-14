// 人机验证。只有服务器说需要时才出现，一张票只用一次。
import { h } from "/ui/dom.js";

const SCRIPT = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
const aborted = () => new DOMException("Aborted", "AbortError");
let loading = null;

function load() {
  loading ||= new Promise((resolve, reject) => {
    if (window.turnstile) return resolve(window.turnstile);
    const script = h("script", { src: SCRIPT, async: true });
    script.onload = () => window.turnstile ? resolve(window.turnstile) : reject(new Error("turnstile_unavailable"));
    script.onerror = () => { script.remove(); reject(new Error("turnstile_unavailable")); };
    document.head.append(script);
    setTimeout(() => reject(new Error("turnstile_unavailable")), 15000);
  }).catch(error => { loading = null; throw error; });
  return loading;
}

function problem(code) {
  const value = String(code || "");
  if (/^(300|600)[0-9]{3}$/.test(value)) return "turnstile_browser_rejected";
  if (["110600", "110620"].includes(value)) return "turnstile_timeout";
  if (["110100", "110110", "110200", "400020", "400021", "400070"].includes(value)) return "turnstile_configuration_invalid";
  return { 200100: "turnstile_clock_invalid", 200500: "turnstile_unavailable" }[value] || "turnstile_required";
}

/** A fresh token, or "development-bypass" where the site has no challenge configured. */
export async function humanToken(host, container, action, signal) {
  const sitekey = host.state.config?.turnstile_site_key;
  if (!sitekey) return "development-bypass";
  const status = h("p", { role: "status" }, "正在加载人机验证……"), slot = h("div");
  container.replaceChildren(status, slot);
  container.hidden = false;
  try {
    const turnstile = await load();
    if (signal?.aborted) throw aborted();
    status.textContent = "点一下完成验证，之后会自动继续。";
    return await new Promise((resolve, reject) => {
      let widget = null, interrupted = 0;
      const finish = (error, token) => {
        clearTimeout(timer);
        signal?.removeEventListener("abort", cancel);
        if (widget !== null) try { turnstile.remove(widget); } catch { /* Already gone. */ }
        if (error) reject(error); else resolve(token);
      };
      const cancel = () => finish(aborted()), timer = setTimeout(() => finish(new Error("turnstile_timeout")), 120000);
      signal?.addEventListener("abort", cancel, { once: true });
      widget = turnstile.render(slot, { sitekey, action, execution: "execute", appearance: "interaction-only", size: slot.clientWidth < 300 ? "compact" : "normal",
        retry: "auto", "retry-interval": 8000, callback: token => finish(null, token),
        "error-callback": code => {
          if (String(code) === "200500" && ++interrupted <= 2) { status.textContent = "验证断了一下，正在重试……"; return; }
          finish(new Error(problem(code)));
        },
        "unsupported-callback": () => finish(new Error("turnstile_browser_unsupported")),
        "expired-callback": () => finish(new Error("turnstile_expired")), "timeout-callback": () => finish(new Error("turnstile_timeout")) });
      turnstile.execute(widget);
    });
  } finally {
    container.replaceChildren();
    container.hidden = true;
  }
}
