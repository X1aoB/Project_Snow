// 设置 · 声音额度：余额、充值、退款和明细。金额在服务器上用整数微元记，这里只负责显示。
import { h, icon, ask, toast, clock, dayLabel, dateLabel } from "/ui/dom.js";
import { group, row } from "/ui/parts.js";
import { agreement } from "/ui/legal.js";
import { accountProblem, confirmed, openLogin } from "/ui/login.js";

const PROBLEMS = { payment_unavailable: "现在还不能充值，收款还没有开通。", below_minimum_topup: "最少充 1 元。", above_maximum_topup: "一次最多充 1000 元。", account_closing: "账号正在注销，不能充值。", nothing_to_refund: "没有可以退的额度。", refunds_disabled: "现在还不能退款，请稍后再来。" };
/** Enough digits that a line costing a fraction of a cent does not read as free. */
export const yuan = (micro, { sign = false } = {}) => { const value = Math.abs(micro) / 1e6, digits = value && value < .1 ? value < .001 ? 5 : 4 : 2; return `${micro < 0 ? "− " : sign ? "+ " : ""}${sign ? "" : "¥ "}${value.toFixed(digits)}`; };
const KINDS = { topup: "充值", refund: "退款完成", refund_hold: "申请退款", refund_return: "没有退成，还回来" };
const WAIT = { requested: "正在处理", done: "已经退回", declined: "没有退成" };

/** Every sentence is one hold and its outcome; the visitor wants to see one line with what it cost. */
export function statement(entries) {
  const rows = [], speech = new Map();
  for (const entry of entries) {
    if (["held", "settled", "failed", "cancelled", "unknown", "reconciled"].includes(entry.kind)) {
      const known = speech.get(entry.reference);
      if (known) { known.micro += entry.delta_micro; if (entry.created < known.at) known.at = entry.created; continue; }
      const item = { title: `听她说了 ${entry.characters} 个字`, at: entry.created, micro: entry.delta_micro, state: entry.status };
      speech.set(entry.reference, item);
      rows.push(item);
    } else if (entry.delta_micro || entry.kind === "refund") rows.push({ title: KINDS[entry.kind] || "调整", at: entry.created, micro: entry.delta_micro });
  }
  return rows.map(item => ({ ...item, note: item.state === "unknown" ? "结果还在查，先冻结" : item.state === "failed" || item.state === "cancelled" ? "没有合成成功，没有扣钱" : "" }));
}

// What was chosen survives a redraw: nobody may pay ¥ 10 after picking ¥ 1.
const choice = { amount: 0, own: "", agreed: false, order: null };
export async function walletPage(host, redraw) {
  const head = [h("h1", { tabIndex: -1 }, "声音额度"), h("p", {}, "让角色开口说话。按百炼官方价 1 比 1 扣，不加价。需要登录。")], me = host.state.account;
  if (!me?.signed_in) return [...head, h("section.grp.card", {}, icon("mic"), h("div", {}, h("b", {}, "登录后才能用声音"), h("small", {}, "额度记在你的账号上，换设备也在。")), h("button.btn.primary", { onclick: async () => { if (await openLogin(host)) redraw(); } }, "登录"))];
  const { credit, entries, next } = await host.v2("/credit"), say = error => toast(PROBLEMS[error?.message] || accountProblem(host, error)), rate = credit.rate_micro_per_10000;
  // One Chinese character is billed as two.
  const words = Math.floor(credit.available_micro / rate * 5000), waiting = credit.refunds.filter(item => item.status === "requested"), changed = async () => { await host.loadAccount(); host.emit("credit-changed", {}); redraw(); };

  // ---------- 充值 ----------
  if (!choice.amount && !choice.own) choice.amount = credit.choices_yuan.includes(10) ? 10 : credit.choices_yuan[0];
  const own = h("input", { type: "number", inputMode: "numeric", min: credit.minimum_yuan, max: credit.maximum_yuan, step: 1, placeholder: "自选整数", "aria-label": "自选整数金额", value: choice.own, oninput: () => { const value = Number(own.value); choice.own = own.value; choice.amount = Number.isInteger(value) && value >= credit.minimum_yuan && value <= credit.maximum_yuan ? value : 0; paint(); } });
  const field = h("label.field", {}, "¥", own), choices = h("div.amt", { role: "radiogroup", "aria-label": "充多少" }, credit.choices_yuan.map(value => h("button", { role: "radio", dataset: { value }, onclick: () => { own.value = choice.own = ""; choice.amount = value; paint(); } }, `¥ ${value}`)), field);
  const agreed = h("input", { type: "checkbox", checked: me.accepted?.voice_credit === true || choice.agreed, onchange: () => { choice.agreed = agreed.checked; } }), pay = h("button.btn.primary", { onclick: () => void topUp() });
  function paint() {
    for (const button of choices.querySelectorAll("button")) button.setAttribute("aria-checked", String(!own.value && Number(button.dataset.value) === choice.amount));
    field.classList.toggle("on", Boolean(own.value && choice.amount));
    pay.textContent = choice.amount ? `充值 ¥ ${choice.amount}` : `${credit.minimum_yuan} 到 ${credit.maximum_yuan} 元`;
    pay.disabled = !choice.amount;
  }
  async function topUp() {
    if (!agreed.checked) { toast("先看一眼《声音额度与退款说明》，再勾选同意。"); return agreed.focus(); }
    pay.disabled = true;
    try {
      // A lost reply repeats the same order instead of opening another.
      if (choice.order?.yuan !== choice.amount) choice.order = { id: crypto.randomUUID(), yuan: choice.amount };
      const { order } = choice;
      await host.v2("/credit/topup", { method: "POST", body: JSON.stringify({ order_id: order.id, yuan: order.yuan, accepted: { voice_credit: me.documents.voice_credit } }) });
      if (!await ask({ title: `本机演示：付 ¥ ${order.yuan}`, note: "还没有接收款渠道，这里假装付款成功，不会花真钱。", action: "假装付好了" })) return;
      await host.v2("/credit/preview-pay", { method: "POST", body: JSON.stringify({ order_id: order.id }) });
      toast(`充好了 ¥ ${order.yuan}`);
      Object.assign(choice, { amount: 0, own: "", agreed: false, order: null });
      await changed();
    } catch (error) { say(error); } finally { paint(); }
  }

  // ---------- 退款 ----------
  const refund = async () => {
    const cents = Math.floor(credit.available_micro / 10000) / 100;
    if (!await ask({ title: `退回全部剩余的 ¥ ${cents.toFixed(2)}？`, note: "原路退回，不收手续费。申请后这部分先冻结，3 个工作日内处理。不足 1 分的零头退不了。", action: "申请退款" })) return;
    try { if (await confirmed(host, () => host.v2("/credit/refund", { method: "POST", body: "{}" }), "退款前，确认一次是你。")) { toast("申请好了，处理完会显示在这里"); await changed(); } } catch (error) { say(error); }
  };

  // ---------- 明细 ----------
  const lines = h("div"), more = h("button.btn.sm.load-more", { hidden: !next, onclick: async () => {
    more.disabled = true;
    try { const page = await host.v2(`/credit?before=${cursor}`); all.push(...page.entries); cursor = page.next; more.hidden = !cursor; list(); } catch (error) { say(error); } finally { more.disabled = false; }
  } }, "更早的"), all = [...entries];
  let cursor = next;
  const time = text => { const at = Date.parse(text); return `${dayLabel(at)} ${clock(at)}`; }, list = () => lines.replaceChildren(...statement(all).map(item => row(item.title, [time(item.at), item.note].filter(Boolean).join(" · "), h(item.micro > 0 ? "b.num.plus" : "b.num", {}, item.micro ? yuan(item.micro, { sign: true }) : "0.00"))), ...(all.length ? [] : [h("p.prose", {}, "还没有用过。")]));
  list();
  paint();
  return [...head,
    h("div.wallet", {}, h("section.wl", {}, h("small", {}, "余额"), h("b.num", {}, yuan(credit.available_micro)), h("p", {}, words ? `大约还能说 ${words >= 10000 ? `${(words / 10000).toFixed(1)} 万字` : `${words} 字`}` : "充一点，就能听她说话"), h("div.tags", {}, h("span", {}, `今天用了 ${yuan(credit.spent_today_micro)}`), h("span", {}, `每天最多 ¥ ${credit.daily_limit_micro / 1e6}`), credit.held_micro ? h("span", {}, `冻结 ${yuan(credit.held_micro)}`) : null)),
      h("section.grp", {}, h("h3", {}, "怎么算钱"), [["官方价", `${rate / 1e6} 元 / 万字符`], ["一个汉字", "算 2 个字符"], ["一句 30 字的话", "不到 1 分钱"], ["充值手续费", "我们承担"]].map(([name, value]) => h("div.ln2", {}, h("span", {}, name), h("b", {}, value))))),
    waiting.length ? group("退款", credit.refunds.slice(0, 5).map(item => row(WAIT[item.status], [time(item.created), item.note].filter(Boolean).join(" · "), h("b.num", {}, yuan(item.amount_micro))))) : null,
    me.account.purge_after_ms ? null : group("充值", choices, h("div.pay-foot", {}, agreement(["voice_credit"], agreed), pay), h("p.prose", {}, "没用完的可以随时申请，一次全部退回，原路返回。语音由 AI 合成，不是真人录音。需要年满 18 岁。")),
    h("section.grp", {}, h("h3", {}, "明细", credit.available_micro >= 10000 ? h("button.link", { onclick: () => void refund() }, "申请退款", icon("chev")) : null), lines, more),
    h("p.fine", {}, `价格自 ${dateLabel(credit.rate_since)} 起执行。`)];
}
