import { h, icon, loadStyles, sheet } from "/ui/dom.js";
import { listModels, mayUseSearch, providerName, validChatModel } from "/ui/line.js";

const family = id => id.split("/").pop().match(/^[a-z]+/i)?.[0].toUpperCase() || "其他";
function specialty(id) {
  if (/reason|thinking|think-|qwq|(?:^|\/)o\d|deepseek-r\d/i.test(id)) return "推理";
  // Model names and self-reported relay metadata cannot establish image capability.
  if (/lite|mini|flash|turbo|haiku|nano|fast|small/i.test(id)) return "轻量";
  return "对话";
}

/** Both point-of-connection and an established line share this picker. */
export async function pickModel(host, onPick) {
  await loadStyles("/ui/models.css");
  const {provider, credential, model: active} = host.state;
  const relay = provider === host.constants.RELAY_PROVIDER;
  return new Promise(resolve => {
    let found, choosing = false, selected = "", filter = "", count = 40;
    const controller = new AbortController(), error = h("p.error", { role:"alert" });
    const search = h("input", { type:"search", placeholder:"搜索模型名称或系列", "aria-label":"型号", autocomplete:"off", maxLength:400 });
    const rows = h("div.line-models", {role:"listbox", "aria-label":"对话模型"}, h("span.loader"));
    const chips = h("div.family-filter", {role:"group", "aria-label":"系列"});
    const stats = h("p.model-stats", {role:"status"}, "正在读取厂商目录…");
    const choose = async name => {
      if (choosing || !validChatModel(name)) return;
      if (credential !== host.state.credential) { error.textContent = "线路已变更，请重新选择。"; return; }
      choosing = true;
      try { await onPick?.(name); selected = name; box.close(); }
      catch (err) { error.textContent = host.displayError(err); }
      finally { choosing = false; }
    };
    const kind = name => ["对话","推理","轻量","多模态"].indexOf(specialty(name));
    function card(name) {
      const used = active === name, best = found.default_model === name;
      return h("button.line-model", { role:"option", dataset:{ category:kind(name) }, "aria-selected":String(used), onclick:() => void choose(name) },
        h("i", {}, family(name).slice(0,2)), h("span", {}, h("b", {}, name), h("small", {}, found.image_input_models?.includes(name) ? "支持识图" : specialty(name),
          mayUseSearch(name) && h("em", {}, "可能另收搜索费"),
          best && h("em", {}, "推荐"), used && h("em", {}, "使用中"))), icon(used ? "check" : "chev"));
    }
    function paint() {
      if (!found) return;
      const query = search.value.trim().toLowerCase();
      const all = found.models.filter(id => (!filter || family(id) === filter) && id.toLowerCase().includes(query));
      const rank = id => id === active ? 0 : id === found.default_model ? 1 : 2;
      all.sort((a,b) => rank(a) - rank(b));
      stats.textContent = "可选模型 · " + all.length;
      rows.replaceChildren(...all.slice(0, count).map(card));
      if (count < all.length) rows.append(h("button.link", {onclick:() => { count += 40; paint(); }}, "显示更多"));
      if (!all.length) rows.append(h("p.empty", {}, query ? "没有匹配的对话模型" : "没有识别到可用的对话模型，请检查厂商权限。"));
      if (relay && query && !found.models.some(id => id.toLowerCase() === query) && validChatModel(query)) {
        rows.append(h("button.btn.sm", { onclick:() => void choose(search.value.trim()) }, "使用自定义中转型号"));
      }
    }
    rows.onkeydown = event => {
      const delta = {ArrowDown:1, ArrowUp:-1}[event.key];
      if (!delta) return;
      if (delta < 0 && event.target === rows.firstElementChild) {
        event.preventDefault();
        search.focus();
        return;
      }
      const target = delta > 0 ? event.target.nextElementSibling : event.target.previousElementSibling;
      if (target) { event.preventDefault(); target.focus(); }
    };
    const box = sheet({title:"选择对话模型", className:"model-picker", note:providerName(host,provider) + " · 仅列出支持文字对话的型号",
      body:[h("label.field", {}, icon("search"), search), chips, error, stats, rows],
      onclose:() => { controller.abort(); resolve(selected); }});
    search.oninput = () => { count = 40; paint(); };
    search.onkeydown = event => {
      if (event.isComposing || event.keyCode === 229 || !["Enter", "ArrowDown"].includes(event.key)) return;
      const matches = rows.querySelectorAll(".line-model");
      if (!matches.length) return;
      event.preventDefault();
      if (event.key === "Enter" && matches.length === 1) matches[0].click();
      else matches[0].focus();
    };
    search.focus({preventScroll:true});
    void listModels(host, controller.signal).then(catalogue => {
      if (!box.dialog.open) return;
      found = catalogue;
      const families = [...new Set(found.models.map(family))];
      if (families.length > 1) for (const key of ["", ...families]) {
        const button = h("button", { "aria-pressed":String(!key), onclick:() => {
          filter = key; count = 40;
          for (const child of chips.children) child.setAttribute("aria-pressed", String(child === button));
          paint();
        } }, key || "全部");
        chips.append(button);
      }
      paint();
    }).catch(err => {
      if (!box.dialog.open) return;
      found = { models:[] }; error.textContent = host.displayError(err); paint();
    });
  });
}
