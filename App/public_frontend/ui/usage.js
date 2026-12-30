// 用量：只在这台设备上统计，分开看你发起的和她们发起的。
import { h, dateLabel, dayKey, segmented, loadOptionalModule } from "/ui/dom.js";
import { hasVoices } from "/ui/voice-access.js";
import { empty, face } from "/ui/parts.js";
import { autoUsage } from "/ui/heim-auto.js";
import { closedHeimReceipt } from "/ui/heim-invitations.js";

const SVG = "http://www.w3.org/2000/svg", RANGES = [["1", "今天"], ["7", "近 7 天"], ["30", "近 30 天"]], HEIGHT = 200, BASE = 166, TOP = 18, LEFT = 34;
function svg(tag, attributes = {}, ...children) {
  const node = document.createElementNS(SVG, tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, String(value));
  node.append(...children);
  return node;
}
const short = value => value >= 1e8 ? `${(value / 1e8).toFixed(1)} 亿` : value >= 1e4 ? `${(value / 1e4).toFixed(1)} 万` : value.toLocaleString("zh-CN");

/** One column a day: the visitor's calls at the bottom, theirs on top. */
function chart(days) {
  // Drawn for the space there is: a wide picture shrunk to a phone would have unreadable labels.
  const phone = matchMedia("(max-width: 820px)").matches, WIDTH = phone ? 330 : 900;
  const most = Math.max(4, ...days.map(day => day.mine + day.hers)), step = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000].find(size => most / size <= 4) || Math.ceil(most / 4), ceiling = Math.ceil(most / step) * step;
  const y = value => BASE - value / ceiling * (BASE - TOP), wide = (WIDTH - LEFT) / days.length, bar = Math.min(34, wide * .62), picture = svg("svg", { viewBox: `0 0 ${WIDTH} ${HEIGHT}`, role: "group", "aria-label": "每天的调用次数" });
  for (let value = 0; value <= ceiling; value += step) picture.append(svg("line", { x1: LEFT, x2: WIDTH, y1: y(value), y2: y(value), stroke: "var(--line)" }), svg("text", { x: LEFT - 8, y: y(value) + 4, "text-anchor": "end", "font-size": 12, fill: "var(--muted)" }, String(value)));
  const tip = h("div.chart-tip", { hidden: true }), box = h("section.chart", {}, h("header", {}, "每天的调用次数", h("span.lg", {}, h("span", {}, h("i", { style: { background: "var(--chart-a)" } }), "你发起"), h("span", {}, h("i", { style: { background: "var(--chart-b)" } }), "她们发起"))), picture, tip);
  days.forEach((day, index) => {
    const x = LEFT + wide * index + (wide - bar) / 2, cap = (from, to) => { const top = y(to), bottom = y(from), round = Math.min(4, (bottom - top) / 2); return `M${x} ${bottom}V${top + round}Q${x} ${top} ${x + round} ${top}H${x + bar - round}Q${x + bar} ${top} ${x + bar} ${top + round}V${bottom}Z`; };
    const words = `${dateLabel(day.key, { weekday: true })}，你发起 ${day.mine} 次，她们发起 ${day.hers} 次`, column = svg("g", { "data-day": day.key, tabindex: 0, role: "img", "aria-label": words }, svg("rect", { class: "hit", x: LEFT + wide * index, y: 0, width: wide, height: BASE, fill: "transparent" }));
    if (day.mine) column.append(svg("path", { d: day.hers ? `M${x} ${BASE}V${y(day.mine)}H${x + bar}V${BASE}Z` : cap(0, day.mine), fill: "var(--chart-a)" }));
    if (day.hers) column.append(svg("path", { d: cap(day.mine, day.mine + day.hers), fill: "var(--chart-b)", stroke: "var(--surface)", "stroke-width": day.mine ? 2 : 0 }));
    const every = days.length > 10 ? phone ? 10 : 5 : phone ? 2 : 1, last = index === days.length - 1;
    if (last || (days.length - 1 - index) % every === 0) column.append(svg("text", { x: last && wide < 30 ? WIDTH : x + bar / 2, y: HEIGHT - 10, "text-anchor": last && wide < 30 ? "end" : "middle", "font-size": 12.5, "font-weight": last ? 700 : 400, fill: last ? "var(--ink)" : "var(--muted)" }, last ? "今天" : dateLabel(day.key).replace(/^.*年/, "")));
    const show = () => {
      tip.replaceChildren(dateLabel(day.key, { weekday: true }), h("br"), `你发起 ${day.mine} · 她们发起 ${day.hers}`);
      tip.hidden = false;
      const size = picture.getBoundingClientRect(), outer = box.getBoundingClientRect(), scale = size.width / WIDTH, half = tip.offsetWidth / 2;
      tip.style.left = `${Math.max(half + 6, Math.min(outer.width - half - 6, size.left - outer.left + (x + bar / 2) * scale))}px`;
      tip.style.top = `${size.top - outer.top + y(day.mine + day.hers) * scale - 8}px`;
    };
    for (const type of ["pointerenter", "focus"]) column.addEventListener(type, show);
    for (const type of ["pointerleave", "blur"]) column.addEventListener(type, () => { tip.hidden = true; });
    picture.append(column);
  });
  return box;
}

function paintVoice(host, body, { total, rows }) {
  const card = (title, amount, note) => h("div", {}, h("small", {}, title), h("b", {}, amount.toLocaleString("zh-CN")), h("small", {}, note));
  const figure = item => h("td.r", {}, item.toLocaleString("zh-CN"));
  const unknown = item => item.speech + item.preview - item.estimatedCount;
  const estimate = item => !item.estimatedCount && unknown(item) > 0 ? "—"
    : item.estimatedCharacters.toLocaleString("zh-CN") + (unknown(item) > 0 ? "*" : "");
  const person = item => {
    const character = host.characterById(item.characterId);
    return h("tr", {}, h("td", {}, h("span.w", {}, character && face(host, character), character?.display_name || "已下线的角色")),
      figure(item.speech), figure(item.preview), figure(item.characters), figure(item.draw), figure(item.uncertain), h("td.r", {}, estimate(item)));
  };
  body.replaceChildren(h("div.hero.four", {},
    card("合成次数", total.speech + total.preview, `台词 ${total.speech} · 试听 ${total.preview}`),
    card("合成字数", total.characters, total.missing ? `另有 ${total.missing} 次字数未知` : "台词和试听的原文字数"),
    card("计费字符（估算）", estimate(total), unknown(total) > 0 ? `有 ${unknown(total)} 笔无法估算` : "按百炼语音合成规则折算"),
    card("抽取次数", total.draw, `另有 ${total.uncertain} 笔语音操作待核对`)),
    rows.length ? h("div.scroll-x", {}, h("table.table", {}, h("thead", {}, h("tr", {}, h("th", {}, "角色"),
      ["台词", "试听", "原文字数", "抽取", "待核对", "计费字符（估算）"].map(title => h("th.r", {}, title)))), h("tbody", {}, rows.map(person)))) :
      empty("sound", "这段时间没有语音记录"),
    h("p.note", {}, "本机统计台词和试听的原文字数。估算百炼计费字符时，每个汉字计 2 个字符，其他字符各计 1 个，实际用量以百炼账单为准。重播缓存不计次数，待核对的操作不计入成功次数。",
      unknown(total) > 0 ? " 缺少估算数据的记录只保留原文字数。* 表示部分记录可估算，— 表示没有可用的估算记录。" : ""));
  host.bindAvatarImages(body);
}

let range = "7";
export async function usagePage(host) {
  const logic = await host.logic(), body = h("div"), groups = host.groups();
  let channel = "chat", revision = 0;
  async function draw() {
    const mine = ++revision;
    const count = Number(range), today = dayKey(), days = Array.from({ length: count }, (_, index) => new Date(Date.parse(today) - (count - 1 - index) * 86400000).toISOString().slice(0, 10)), owners = new Map(), columns = [];
    if (channel === "voice") {
      try {
        const { voiceUsage } = await loadOptionalModule("/ui/voice-usage.js");
        const summary = await voiceUsage(host, new Set(days));
        if (mine === revision) paintVoice(host, body, summary);
      } catch {
        if (mine === revision) body.replaceChildren(empty("sound", "语音用量暂时读不出来"),
          h("button.btn", { onclick: () => void draw() }, "重试"));
      }
      return;
    }
    let unknown = false, hits = 0, misses = 0;
    for (const key of days) {
      const column = { key, mine: 0, hers: 0 };
      for (const item of await logic.usage.byOwner(key)) {
        const id = item.characterId || item.groupId, total = owners.get(id) || { ...item, calls: 0, tokens: 0, hers: 0 }, calls = item.calls || 0, hers = Math.min(calls, item.hers || 0);
        total.calls += calls;
        total.tokens += item.tokens || 0;
        total.hers += hers;
        hits += item.cache?.hit || 0;
        misses += item.cache?.miss || 0;
        unknown ||= item.partial;
        owners.set(id, total);
        column.mine += calls - hers;
        column.hers += hers;
      }
      if (mine !== revision) return;
      columns.push(column);
    }
    const rows = [...owners.values()].filter(item => item.calls || item.tokens).sort((a, b) => b.calls - a.calls), calls = rows.reduce((sum, item) => sum + item.calls, 0), hers = rows.reduce((sum, item) => sum + item.hers, 0), tokens = rows.reduce((sum, item) => sum + item.tokens, 0);
    const named = item => item.characterId ? host.characterById(item.characterId)?.display_name || "已下线的角色" : groups?.group(item.groupId)?.title || "已解散的群";
    const picture = item => item.characterId ? host.characterById(item.characterId) && face(host, host.characterById(item.characterId)) : h("span.faces", {}, (groups?.group(item.groupId)?.members || []).slice(0, 3).map(id => face(host, host.characterById(id))));
    if (mine !== revision) return;
    body.replaceChildren(h("div.hero", {}, h("div", {}, h("small", {}, "调用次数"), h("b", {}, calls.toLocaleString("zh-CN")), h("small", {}, `你发起 ${calls - hers} · 她们发起 ${hers}`)), h("div", {}, h("small", {}, "Tokens"), h("b", {}, short(tokens)), h("small", {}, unknown ? "有几次厂商没有返回用量，没算进去" : "输入和输出合计")),
      h("div", {}, h("small", {}, "聊得最多"), h("b", {}, rows.length ? named(rows[0]) : "还没有"), h("small", {}, rows.length ? `${rows[0].calls} 次 · ${short(rows[0].tokens)} Tokens` : "去找她们聊聊吧"))),
    hits + misses ? h("p.note", {},
      `输入缓存命中率 ${(100 * hits / (hits + misses)).toFixed(1)}% · 命中 ${hits.toLocaleString("zh-CN")} · 未命中 ${misses.toLocaleString("zh-CN")} Tokens。仅统计线路返回了缓存明细的输入。`)
      : calls ? h("p.note", {}, "这段时间没有可用的输入缓存明细。") : "",
    count > 1 ? chart(columns) : "", rows.length ? h("div.scroll-x", {}, h("table.table", {}, h("thead", {}, h("tr", {}, h("th", {}, "和谁"), h("th.r", {}, "调用"), h("th.r", {}, "Tokens"), h("th.r", {}, "她们发起"))),
      h("tbody", {}, rows.map(item => h("tr", {}, h("td", {}, h("span.w", {}, picture(item), named(item))), h("td.r", {}, item.calls.toLocaleString("zh-CN")), h("td.r", {}, short(item.tokens)), h("td.r", {}, String(item.hers))))))) : empty("bars", "这段时间没有调用过线路"));
    host.bindAvatarImages(body);
  }
  await draw();
  const scope = host.state.config?.accounts?.enabled ? "只统计当前账号或访客在本设备上的用量。" : "只统计你在这台设备上的用量。";
  const note = host.state.config?.offline_preview ? "前瞻版只用本机模拟回复，不调用付费模型。" : scope + "按香港时间算一天，费用以厂商账单为准。";
  return [h("div.phead", {}, h("div", {}, h("h1", { tabIndex: -1 }, "用量"), h("p", {}, note)), segmented("时间", RANGES, range, async next => { range = next; await draw(); })),
    closedHeimReceipt(host, draw),
    ...((host.state.config?.voice || hasVoices(host)) ? [h("div", {}, segmented("用量类别", [["chat", "聊天用量"], ["voice", "语音用量"]], channel, async next => { channel = next; await draw(); }))] : []), body, autoUsage(host)];
}
