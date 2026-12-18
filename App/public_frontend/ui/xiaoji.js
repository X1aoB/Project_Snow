// The guide is device-local. Never store account details, credentials or text.
import { h, icon, sheet, loadStyles, toast, greetingPeriod } from "/ui/dom.js";
import { privateVoice } from "/ui/voice-access.js";

const TOUR = "project-snow-public:tour:1";
const seen = host => host.localPreferences.getItem(TOUR);
const portrait = () => h("img", { src: "/shared/brand/xiaoji-icon-64.png", width: 52, height: 52, alt: "" });
const available = () => !document.hidden && !document.body.inert && !document.querySelector("dialog[open], .menu");

export async function greet(host) {
  await loadStyles("/ui/xiaoji.css");
  if (!available() || document.getElementById("home-surface").hidden) return;
  const resume = Number(seen(host)) > 0;
  const box = sheet({ title: greetingPeriod(new Date().getHours()) + "好，分析员", className: "xiaoji-sheet",
    body: h("div.tour-greeting", {}, portrait(), h("p", {}, "我是小吉。想熟悉一下终端，还是去官网逛逛？")),
    foot: [
      h("button.btn", { onclick: () => { box.close(); void showTour(host).catch(() => toast("教程暂时没加载好，请稍后再试。")); } }, resume ? "继续教程" : "小吉教程"),
      h("a.btn.primary", { href: "/official/" }, "去官网看看", icon("go"))
    ] });
}

const settings = ["#open-settings", ".tabs [data-tab=me]"];
const line = "[data-tour=line]", usage = "#open-usage";
function steps(host) {
  const config = host.state.config;
  const simulated = config.simulated_review === true && config.local_connected === true &&
    ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
  const draw = !privateVoice(host) && config.voice_draw?.characters?.some(item => host.characterById(item.character_id));
  return [
    { title: "通讯线路", targets: [line, ...settings], copy: target => {
      if (simulated) return "分析员，我是小吉。这里已接好模拟线路，别输入真实密钥。教程结束后，可在「通讯线路」查看 API 设置。";
      if (!target.matches(line) || !host.configuredProviders().length || config.offline_preview)
        return "我是小吉。这里暂时没有可接入的 API 线路。你可以先看看角色资料。";
      return "分析员，我是小吉。这里是通讯线路。教程结束后，你可以选服务商，填自己的 API Key，选好模型再接通。别把密钥发进聊天。";
    } },
    { title: "发消息和见面", targets: ["[data-tour=visit]", ".tabs [data-tab=list]", "#character-list .row-main", ".map-key"],
      copy: target => target.matches("[data-tour=visit]") ? "「去见她」能让你们面对面聊天。想留在通讯器里？从消息列表选一位角色，给她发消息就好。"
        : "从消息列表选一位角色，接通线路就可以聊天。想面对面聊，可以用首页的「去见她」或从基地地图去找她。" },
    { title: "和大家一起聊", targets: ["[data-tour=gather]", "[data-tour=group]", "#create-group", ".map-key"],
      copy: target => target.matches(".map-key") ? "这里可以看她们在哪儿。当前没有开放多人聊天入口。"
        : "小聚是面对面聊天，群聊用通讯器。先选参与角色，人数越多，每轮用量可能越高。" },
    { title: "角色声音", targets: ["[data-tour=mic]", ...settings],
      copy: target => {
        const mic = target.matches("[data-tour=mic]");
        const place = target.matches("[data-tab=me]") ? "我的" : "设置";
        const lead = mic ? "这里能管理角色声音。" : `声音功能开放后，会出现在「${place}」里。`;
        if (simulated) return lead + "语音抽奖能为角色选朗读音色。" +
          (mic ? "本机演示" : "本机演示未开放抽奖") + "，不要填写真实的百炼密钥。";
        if (!draw || !mic) return lead + "语音抽奖能为角色选朗读音色。目前没有开放语音抽奖，你可以照常用文字聊天。";
        return "「声音复刻」的语音抽奖需要百炼 API Key，开放的角色有「抽一个」入口。生成和删除音色免费。试听和朗读合成语音，按百炼用量计费。";
      } },
    { title: "用量和隐私", targets: [usage, "[data-tour=user]", ...settings],
      copy: target => (simulated ? "演示不调用真实线路。正式使用时，" : "") +
        "聊天内容会发给所选服务商，按你的线路计费。" +
        (target.matches(usage) ? "这里可以查看用量。" : "在「我的」里查看用量。") +
        (host.state.account?.records ? "到「账号与记录」检查同步和备份，在「聊天」管理主动消息。" : "请妥善保管本机记录和备份。") }
  ];
}

export async function showTour(host, automatic = false) {
  const session = host.state.account?.session_id, hash = location.hash;
  const launch = "#home-surface .welcome .xiaoji";
  const opener = !automatic && document.querySelector(launch + ":focus");
  const [, view, detail] = /^#(page|home)(?:\/([^/]*))?$/.exec(hash) || [];
  const module = await import("/ui/tour-anchor.js");
  await loadStyles("/ui/xiaoji.css");
  if (session !== host.state.account?.session_id || hash !== location.hash || !available() || (automatic && !canOffer(host))) return;
  const remember = value => {
    if (host.state.account?.signed_in && session === host.state.account.session_id) host.localPreferences.setItem(TOUR, value);
  };
  if (view === "page") host.go("home", "", { replace: true });
  const stop = module.guide(steps(host), Number(seen(host)) - 1, remember, () => {
    offAccount();
    offRoute();
    if (view === "page" && location.hash === "#home" && session === host.state.account?.session_id)
      host.go("page", detail, { replace: true });
    // Native dialog focus restoration cannot reach a launcher replaced by a home refresh.
    else if (opener && !opener.isConnected && location.hash === hash && session === host.state.account?.session_id &&
        !host.state.changingAccount && available() && document.hasFocus() && document.activeElement === document.body)
      document.querySelector(launch)?.focus({ preventScroll: true });
  });
  const offAccount = host.on("account-changed", () => { if (session !== host.state.account?.session_id) stop(); });
  const offRoute = host.on("route-changed", ({ view }) => { if (view !== "home") stop(); });
}

const canOffer = host => host.state.account?.signed_in && !seen(host) && host.state.writerOwned &&
  !host.state.changingAccount && !host.state.cloud?.working && !host.editingComposer() && available() &&
  ["", "#home", "#page/me", "#page/account"].includes(location.hash);
let watching = false;
export function offerTour(host) {
  if (watching || seen(host)) return;
  watching = true;
  let timer;
  const schedule = () => {
    clearTimeout(timer);
    if (seen(host)) {
      for (const off of listeners) off();
      document.removeEventListener("close", schedule, true);
      document.removeEventListener("visibilitychange", schedule);
      watching = false;
      return;
    }
    timer = setTimeout(() => {
      // Login, identity confirmation and record adoption always take priority.
      if (canOffer(host)) void showTour(host, true).catch(() => {});
    }, 450);
  };
  const listeners = ["route-changed", "account-changed", "cloud-changed"].map(type => host.on(type, schedule));
  document.addEventListener("close", schedule, true);
  document.addEventListener("visibilitychange", schedule);
  schedule();
}
