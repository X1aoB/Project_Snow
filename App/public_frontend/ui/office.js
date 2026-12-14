// 账目：只有管理员账号看得到。这里不动钱，只记账；真正的付款、提现和退款都在银行、收款渠道和百炼那边做。
import { h, icon, sheet, toast, clock, dayKey, dayLabel, dateLabel } from "/ui/dom.js";
import { group, row, saveFile } from "/ui/parts.js";
import { accountProblem, confirmed } from "/ui/login.js";

const money = micro => `¥ ${(micro / 1e6).toFixed(2)}`, when = text => `${dayLabel(Date.parse(text))} ${clock(Date.parse(text))}`;
const PROBLEMS = { channel_reference_required: "先在收款渠道退钱，再把退款单号填进来。", refund_already_decided: "这一笔已经处理过了。", invalid_reference: "单号或凭据太短，再检查一下。", transfer_conflict: "这一笔已经登记过，内容不一样。", invalid_amount: "金额不对。", books_do_not_balance: "账对不上：有人直接改过数据库。先别处理退款。", closed_day_changed: "已经结过的账被改过。先别处理退款。" };
const KINDS = { payout: ["提现", "从收款渠道转到你的银行卡"], provider: ["充百炼", "从你的银行卡充进百炼"], float: ["垫钱", "从你的银行卡转回收款渠道，比如余额不够退款时"] };

function form(host, { title, note, fields, action, send, done }) {
  const error = h("p.error", { role: "alert" }), submit = h("button.btn.primary", { type: "submit" }, action), body = h("form.stack", { id: "office-form", onsubmit: async event => {
    event.preventDefault();
    submit.disabled = true;
    error.textContent = "";
    try { await done(await confirmed(host, send, "改账目前，确认一次是你。")); box.close(); } catch (problem) { error.textContent = PROBLEMS[problem.message] || accountProblem(host, problem); } finally { submit.disabled = false; }
  } }, fields, error);
  submit.setAttribute("form", body.id);
  const box = sheet({ title, note, body: [body], foot: [h("button.btn", { onclick: () => box.close() }, "取消"), submit] });
  body.querySelector("input, select, textarea")?.focus();
}
const named = (label, control) => h("label.named", {}, label, h("span.field", {}, control));

export async function officePage(host) {
  const call = (path, body) => host.v2(`/office${path}`, body ? { method: "POST", body: JSON.stringify(body) } : {}), body = h("div");
  let data = await confirmed(host, () => call(""), "账目只给你看，打开前确认一次是你。");
  const head = [h("h1", { tabIndex: -1 }, "账目"), h("p", {}, "只有你的管理员账号看得到。这里只记账，不动钱。")];
  if (!data) return [...head, h("div.none", {}, h("p", {}, "没有确认，账目没有打开。"))];

  const refund = item => form(host, { title: `退款 ${money(item.amount_micro)}`, note: "先去收款渠道，找到这笔付款，按这个金额退。退好后把渠道给的退款单号填在这里。", action: "已经退了",
    fields: [h("div.ln2", {}, h("span", {}, "付款单号"), h("b", {}, item.order_id)), h("div.ln2", {}, h("span", {}, "当时付了"), h("b", {}, `${money(item.paid_micro)} · ${when(item.paid_at)}`)), named("渠道退款单号", item.input = h("input", { maxLength: 120, autocomplete: "off" }))],
    send: () => call(`/refunds/${item.request_id}`, { outcome: "paid_back", channel_reference: item.input.value.trim(), note: "" }), done: reply => { if (reply) { draw(reply); toast("记下了，用户那边显示已经退回"); } } });
  const decline = item => form(host, { title: "不退这一笔？", note: "额度会还给用户，原因用户看得到。", action: "不退", fields: [named("原因", item.reason = h("input", { maxLength: 200, autocomplete: "off" }))],
    send: () => { if (!item.reason.value.trim()) throw Error("invalid_reference"); return call(`/refunds/${item.request_id}`, { outcome: "declined", channel_reference: "", note: item.reason.value.trim() }); }, done: reply => { if (reply) { draw(reply); toast("额度还回去了"); } } });
  const settle = item => form(host, { title: "查清一句话", note: "在百炼的调用记录里找到这个时间的这一次，看它按多少字符计费。没有这一次就填 0，钱会全部还给用户。", action: "结清",
    fields: [h("div.ln2", {}, h("span", {}, "时间"), h("b", {}, when(item.created))), h("div.ln2", {}, h("span", {}, "预计"), h("b", {}, `${item.billable_characters} 字符 · ${money(item.reserved_micro)}`)), named("百炼计费的字符数", item.count = h("input", { type: "number", min: 0, max: 20000, step: 1, value: "0" })), named("凭据：把那一行账单粘贴进来", item.proof = h("input", { maxLength: 2000, autocomplete: "off" }))],
    send: () => call("/statements", { wallet: item.wallet, request_id: item.request_id, billed_characters: Number(item.count.value), evidence: item.proof.value.trim() }), done: reply => { if (reply) { draw(reply); toast("结清了"); } } });
  const transfer = () => {
    const id = crypto.randomUUID(), kind = h("select", {}, Object.entries(KINDS).map(([value, [name, text]]) => h("option", { value }, `${name}：${text}`))), amount = h("input", { inputMode: "decimal", placeholder: "比如 120.50", autocomplete: "off" }), day = h("input", { type: "date", value: dayKey(), max: dayKey() }), reference = h("input", { maxLength: 120, placeholder: "银行或渠道的流水号", autocomplete: "off" }), note = h("input", { maxLength: 200, placeholder: "可以不写", autocomplete: "off" });
    form(host, { title: "登记一笔转账", note: "先在银行、收款渠道或百炼那边转好，再来这里记一笔。记错了就再记一笔负数冲掉，旧的改不了。", action: "登记", fields: [named("做了什么", kind), named("多少钱（元）", amount), named("哪一天", day), named("流水号", reference), named("备注", note)],
      send: () => {
        const value = /^(-?)(\d{1,6})(?:\.(\d{1,2}))?$/.exec(amount.value.trim());
        if (!value || !reference.value.trim()) throw Error(value ? "invalid_reference" : "invalid_amount");
        // Text to fen without a floating point number in between.
        const fen = (Number(value[2]) * 100 + Number((value[3] || "").padEnd(2, "0"))) * (value[1] ? -1 : 1);
        return call("/transfers", { transfer_id: id, kind: kind.value, fen, day: day.value, reference: reference.value.trim(), note: note.value.trim() });
      }, done: reply => { if (reply) { draw(reply); toast("登记好了"); } } });
  };
  const month = h("input", { type: "month", value: dayKey().slice(0, 7), max: dayKey().slice(0, 7), "aria-label": "哪个月" }), download = async () => {
    try {
      const reply = await confirmed(host, async () => { const response = await fetch(`/public/v2/office/${month.value}.csv`, { credentials: "same-origin" }); if (response.ok) return response.blob(); throw Error((await response.json().catch(() => ({})))?.detail?.code || "request_failed"); }, "导出前，确认一次是你。");
      if (reply) saveFile(reply, `声音额度-${month.value}.csv`);
    } catch (problem) { toast(PROBLEMS[problem.message] || accountProblem(host, problem)); }
  };

  function draw(next) {
    data = next;
    const { cash, today, refunds, unresolved, transfers, days, problem } = data, stand = (name, text, micro) => h("div", {}, h("small", {}, name), h("b.num", {}, money(micro)), h("small", {}, text));
    body.replaceChildren(...[
      problem ? h("div.trouble", {}, h("span", {}, h("b", {}, "停一下。"), ` ${PROBLEMS[problem] || "账目检查没有通过。"}`)) : null,
      h("div.hero.four", {}, stand("收款渠道里应该有", "用户付的，减去手续费、退款和提现", cash.channel_micro), stand("百炼里应该有", "你充进去的，减去用掉的", cash.provider_micro), stand("你手上替用户拿着", "提现后还没充进百炼的", cash.bank_micro), stand("还欠用户的", "没用完的额度，随时可能要退", cash.owed_to_visitors_micro)),
      [cash.channel_micro, cash.provider_micro, cash.bank_micro].some(micro => micro < 0) ? h("p.note", {}, h("b", {}, "有一处是负数，"), "多半是哪笔转账记多了，或者还有充值没到账。记错的再登记一笔负数冲掉。") : h("p.note", {}, cash.short_micro ? `三处加起来比欠用户的少 ${money(cash.short_micro)}，这是你承担的手续费。用户全部来退款时，要自己补上。` : "三处加起来够退给所有用户。", " 把上面的数字和渠道、百炼后台显示的对一对，对不上就看看漏记了哪笔转账。"),
      group(`要处理的退款（${refunds.length}）`, refunds.length ? refunds.map(item => row(money(item.amount_micro), `${when(item.created)} 申请 · 付款单 ${item.order_id.slice(0, 8)}`, h("button.btn.sm.primary", { onclick: () => refund(item) }, "去退款"), h("button.btn.sm", { onclick: () => decline(item) }, "不退"))) : h("p.prose", {}, "没有。")),
      group(`结果不明的语音（${unresolved.length}）`, unresolved.length ? unresolved.map(item => row(`${item.billable_characters} 字符 · ${money(item.reserved_micro)}`, when(item.created), h("button.btn.sm", { onclick: () => settle(item) }, "查清"))) : h("p.prose", {}, "没有。")),
      h("section.grp", {}, h("h3", {}, "转账登记", h("button.link", { onclick: transfer }, icon("plus"), "登记一笔")), transfers.length ? transfers.slice(0, 20).map(item => row(`${KINDS[item.kind][0]} ${money(item.amount_micro)}`, [dateLabel(item.day), item.reference, item.note].filter(Boolean).join(" · "))) : h("p.prose", {}, "还没有登记过。提现、充百炼、垫钱，每做一笔就来记一笔。")),
      group("每天的账", row("今天", `${today.payments} 笔充值 ${money(today.paid_in_micro)} · 用户用掉 ${money(today.spent_micro)} · 百炼成本 ${money(today.provider_micro)} · 手续费 ${money(today.channel_fee_micro)}`),
        days.length ? h("div.scroll-x", {}, h("table.table", {}, h("thead", {}, h("tr", {}, h("th", {}, "日期"), ["充值", "用掉", "百炼", "手续费", "退款", "欠用户"].map(name => h("th.r", {}, name)))), h("tbody", {}, [...days].reverse().slice(0, 14).map(item => h("tr", {}, h("td", {}, dateLabel(item.day)), [item.paid_in_micro, item.spent_micro, item.provider_micro, item.channel_fee_micro, item.refunded_micro, item.owed_to_visitors_micro].map(value => h("td.r", {}, (value / 1e6).toFixed(2)))))))) : null,
        row("导出一个月", "表格文件，金额单位是元。", h("label.field", {}, month), h("button.btn.sm", { onclick: () => void download() }, icon("out"), "导出"))),
      group("钱是怎么走的", h("p.prose", {}, "用户充值 → 钱先到收款渠道（扣掉手续费）→ 你提现到银行卡 → 再充进百炼 → 用户听她说话时，百炼扣掉成本。用户没用完的钱始终是用户的，别花掉。"),
        h("p.prose", {}, "退款从收款渠道原路退。渠道余额不够时，先从银行卡垫钱进去，登记成「垫钱」。")), ].filter(Boolean));
  }
  draw(data);
  return [...head, body];
}
