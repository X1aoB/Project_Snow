// Served by scripts.preview_circles only, before the public module boots.
(() => {
  if (location.hostname !== "127.0.0.1") return;
  const labels = /*SCENES*/{};
  const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
  localStorage.setItem("project-snow-public:welcome:2", "seen");
  localStorage.setItem("project-snow-public:tour:1", "done");
  async function request(action) {
    const r = await fetch("/__circle-preview", { method: "POST", headers: { "Content-Type": "application/json" },
      credentials: "omit", cache: "no-store", body: JSON.stringify({ action }) });
    if (!r.ok) throw Error("无法调整时钟");
    return r.json();
  }
  window.addEventListener("load", async () => {
    const root = document.createElement("details");
    root.id = "preview-clock";
    Object.assign(root.style, { position: "fixed", zIndex: 9999, top: "env(safe-area-inset-top,0px)", right: "6px",
      maxWidth: "min(90vw,370px)", padding: "6px", color: "var(--ink)", background: "var(--surface)",
      border: "1px solid var(--line)", borderRadius: "10px", fontSize: "13px" });
    document.body.append(root);
    const el = (tag, text) => {
      const node = document.createElement(tag);
      node.textContent = text;
      root.append(node);
      return node;
    };
    const summary = el("summary", "本机演示");
    const choose = el("select", "");
    choose.setAttribute("aria-label", "模拟场景");
    for (const [id, label] of Object.entries(labels)) choose.add(new Option(label, id));
    const next = el("button", "下一项"), hour = el("button", "至多一小时"), today = el("button", "看完今天");
    const tip = el("p", "使用合成账号和假模型。每个场景单独授权，切换将刷新页面。");
    for (const node of [next, hour, today, choose]) {
      Object.assign(node.style, { padding: "6px", textDecoration: "underline" });
      node.disabled = true;
    }
    const ready = value => { for (const node of [next, hour, today, choose]) node.disabled = !value; };
    const paint = info => {
      if (info.scene) {
        choose.value = info.scene;
        summary.textContent = "本机演示 · " + labels[info.scene] + " · " + info.now;
      }
      if (info.stop) tip.textContent = info.stop;
    };
    try {
      paint(await request("state"));
      for (let tries = 0; tries < 250 && !window.__projectSnowTest?.firstScreenSettled(); tries++) await delay(60);
      const host = window.__projectSnowTest?.host;
      if (!host?.state.account?.signed_in) throw Error("演示账号未就绪");
      const { currentLine } = await import("/modules/heim-auto.mjs");
      const { startAuto } = await import("/ui/heim-auto.js");
      // Keep each scenario on its local calendar date, independent of the reviewer's zone.
      const prefs = host.state.featurePreferences ||= {};
      prefs.viewPreferences ||= {};
      prefs.viewPreferences.quietHours = { enabled: true, start: "23:00", end: "08:00", timeZone: "Asia/Shanghai" };
      const service = startAuto(host);
      ready(true);
      choose.onchange = async () => {
        ready(false);
        try {
          const data = await request(choose.value);
          const world = ["warned", "muted"].includes(data.scene);
          history.replaceState(null, "", world ? "#circles/world" : "#circles/heim");
          location.reload();
        } catch { tip.textContent = "切换失败，请刷新。"; ready(true); }
      };
      let playing = false;
      async function step(action, all = false) {
        if (playing) { playing = false; return; }
        ready(false);
        playing = true;
        if (all) { today.textContent = "暂停"; today.disabled = false; }
        try {
          for (let i = 0; playing && i < (all ? 180 : 1); i++) {
            if (document.hidden) { tip.textContent = "页面已隐藏，暂停模拟。"; break; }
            const data = await request(action);
            paint(data);
            if (data.stop) break;
            const line = currentLine(host);
            if (!line || !await service.act("tick", line)) {
              tip.textContent = "请等待当前操作完成后再拨时钟。";
              break;
            }
            tip.textContent = "已推进 " + (i+1) + " 个时间点。只用本机模拟回复。";
            if (all) await delay(350);
          }
        } catch { tip.textContent = "演示已暂停，请刷新后重试。"; }
        finally {
          playing = false;
          ready(true);
          today.textContent = "看完今天";
          host.emit("circle-updated", { name: "heim" });
        }
      }
      next.onclick = () => step("next");
      hour.onclick = () => step("hour");
      today.onclick = () => step("next", true);
    } catch { tip.textContent = "本机演示未就绪，请刷新。"; }
  });
})();
