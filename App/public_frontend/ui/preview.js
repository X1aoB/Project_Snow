// Both loopback launchers offer this guide. Nothing starts without a choice.
import { h, sheet, toast, loadStyles } from "/ui/dom.js";
import { group, row } from "/ui/parts.js";
import { openMap } from "/ui/map.js";

export async function openPreview(host, character, { gallery = false } = {}) {
  const connected = host.state.config?.local_connected;
  if (!host.state.config?.offline_preview && !connected) return;
  // A local gallery may suggest one published name, never an action or an arbitrary draft.
  const link = location.hash;
  if (gallery) {
    character = host.state.characters.find(item => link === "#home/preview/" + encodeURIComponent(item.display_name));
    if (!character) return;
  }
  await loadStyles("/ui/panels.css");
  if (gallery && (location.hash !== link || document.querySelector("dialog[open]"))) return;
  const art = host.state.config.scene_art?.places, places = Object.keys(art || {});
  const views = Object.values(art || {}).reduce((sum, item) => sum + (item.periods?.length || 0), 0);
  const resume = h("button.link", { onclick: async () => {
    resume.disabled = true;
    try {
      if (await host.takeOverSession() && box.dialog.open) {
        paused.hidden = true;
        roster.focus();
      }
    } finally { resume.disabled = false; }
  } }, "在这里继续");
  const paused = h("p.note", { hidden: host.state.writerOwned },
    "另一个标签页正在使用。切换后，那里将暂停操作并保留草稿。", resume);
  const enter = (label, action, { needsWriter = false, keepGuide = false } = {}) => h("button.btn.sm", { onclick: async () => {
    if (needsWriter && (!host.state.writerOwned || resume.disabled)) {
      paused.hidden = false;
      resume.focus();
      return;
    }
    if (needsWriter && host.busy()) return toast("还有操作没结束，请稍后再试。");
    if (!keepGuide) box.close();
    try { await action(); } catch { toast("没能打开这个页面，请稍后再试。"); }
  } }, label);
  const roster = h("select", { "aria-label": "选择角色" }, host.state.characters.map(item =>
    h("option", { value: item.character_id, selected: item.character_id === character?.character_id }, item.display_name)));
  const choices = host.state.config.offline_openers || [];
  const topic = h("select", { "aria-label": "开场白" }, h("option", { value: "" }, "我自己写"),
    choices.map(text => h("option", { value: text }, text)));
  if (gallery && choices.includes("你刚刚在忙什么？")) topic.value = "你刚刚在忙什么？";
  const greeting = () => host.visitCharacter(roster.value, { opener: topic.value });
  const box = sheet({
    title: "本机前瞻指南",
    note: connected ? host.state.credential === host.constants.LOCAL_DEMO_SESSION ?
      "当前使用模拟回复。接入 API 或试听声音后，厂商可能收费。" :
      "接入 API 后，见面、聊天和主动来信会调用模型。费用由厂商收取。" : "本机模拟回复，无需 Key，不计费。语音已关闭。",
    body: [
      paused,
      connected && group("本机测试",
        row("通讯线路", "填写自己的 API Key，选择模型。", enter("接入 API", () => host.go("page", "line"))),
        host.state.config.voice_draw?.characters?.length && row("声音复刻", "用百炼抽取、试听并保留音色。", enter("角色声音", () => host.go("page", "voices")))),
      roster.options.length > 0 && group("面对面",
        h("label.field", {}, "角色", roster),
        host.wardrobe?.() && row("她的衣橱", "可以先试穿、看动作，确认后再换装。", enter("试穿装甲",
          () => host.openWardrobe(host.characterById(roster.value), null, { fromGuide: true }),
          { needsWriter: true, keepGuide: true })),
        choices.length > 0 && h("label.field", {}, "开场白", topic),
        row("看看她的表情", choices.length ? "不会覆盖已有草稿或自动发送。" : "见面后就可以和她说话了。", enter("去见她", greeting, { needsWriter: true }))),
      (views > 0 || host.groups()?.canGather?.()) && group("自由探索",
        row("基地地图", "查看房间分布，按名字找到她。", enter("找她们", () => openMap(host))),
        views > 0 && row("逛逛基地", `${places.length} 个地点，${views} 幅风景。可以自由切换时段。`,
          enter("看风景", () => openMap(host, art.beach ? "beach" : places[0]))),
        host.groups()?.canGather?.() && row("一起聊聊", "选几位角色，再挑个见面的地方。",
          enter("发起小聚", () => host.groups()?.composeGroup([], { gathering: true }), { needsWriter: true }))),
      group("试试换设备",
        row("账号与记录", "在另一浏览器用相同的测试账号登录，查看同步结果或导入加密备份。",
          enter("去看看", () => host.go("page", "account")))),
      h("p.note", {}, connected ? "本机版账号和记录与线上分开。" : "账号和记录只存在这台电脑上。请用虚构邮箱和测试密码，不要导入私人记录。",
        h("button.link", { onclick: () => { box.close(); void host.openFeedback(); } }, "写反馈")),
    ],
  });
  if (gallery) history.replaceState(history.state, "", "#home");
}
