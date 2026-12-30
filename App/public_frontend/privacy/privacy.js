// 隐私与素材页。正文是静态的，读不到配置也能看；这里只补上署名，并按网站开着的功能显示对应的段落。
import { h } from "/ui/dom.js";

const $ = id => document.getElementById(id);
const read = async url => { const response = await fetch(url, { credentials: "same-origin" }); if (!response.ok) throw Error("load_failed"); return response.json(); };
const out = (href, text) => h("a", { href, rel: "noreferrer" }, text);

// The same choice as on the main page. There it can also follow the hour, which needs no exactness here.
try {
  const choice = localStorage.getItem("project-snow-public:tone") || "auto", hour = new Date().getHours();
  if (choice === "dark" || (choice === "system" ? matchMedia("(prefers-color-scheme: dark)").matches : choice === "auto" && (hour >= 19 || hour < 5))) document.documentElement.dataset.tone = "dark";
} catch { /* Private storage: stay light. */ }

async function fillConfig() {
  const config = await read("/public/v1/config"), on = { accounts: config.accounts?.enabled, spine: config.group_chat?.features?.spine, scenes: config.scene_art,
    groups: config.group_chat?.enabled || config.group_chat?.gathering_enabled, relay: config.providers?.some(provider => provider.provider_id === "relay"), codex: config.subscription?.enabled,
    vision: config.image_input?.enabled, heim: config.heim_circle?.enabled, world: config.world_circle?.enabled,
    automation: config.heim_circle?.auto_enabled, weather: config.heim_circle?.weather_enabled,
    voicedraw: config.voice_draw?.characters?.length > 0 };
  on.circles = on.accounts && (on.heim || on.world);
  for (const node of document.querySelectorAll("[data-when]")) node.hidden = !on[node.dataset.when];
  for (const node of document.querySelectorAll("[data-unless]")) node.hidden = Boolean(on[node.dataset.unless]);
  for (const [id, link] of [["privacy-project-link", "project_snow"], ["privacy-website-link", "mywebsite"], ["privacy-release-link", "releases"]]) if (config.source_links?.[link]) $(id).href = config.source_links[link];
  if (config.attribution_url) $("download-attributions").href = config.attribution_url;
  $("provider-privacy-links").replaceChildren(...(config.providers || []).map(provider => out(provider.privacy_url || provider.documentation_url, `${provider.display_name} 的隐私说明`)));
  if (!on.accounts) return;
  const { documentText, documentTitle } = await import("/ui/legal.js");
  $("account-documents").replaceChildren(...["terms", "privacy", "key_hosting"].map(name => h("details", { id: `document-${name}` }, h("summary", {}, documentTitle(name)), documentText(name))));
}
async function fillCredits() {
  const { avatars = [], stickers = [], knowledge_data: knowledge = {} } = await read("/public/v1/attributions");
  $("avatar-attribution").replaceChildren(...avatars.map(entry => h("article", {}, h("strong", {}, entry.display_name), h("span", {}, out(entry.file_page_url, "来源页"), ` · 修订 ${entry.source_revision_id} · 上传者 ${entry.source_uploader}`), h("span", {}, out(entry.license_source_page, "许可依据"), ` · ${entry.license} · 已裁剪和转换格式`))));
  $("sticker-attribution-summary").textContent = `来自 BWiki，共 ${stickers.length} 张，每张都记录了文件页、固定修订、上传者、许可依据和修改说明。`;
  $("knowledge-attribution-summary").textContent = `来自 ${knowledge.source_count || "全部"} 个公开页面的固定修订（资料包 ${knowledge.version || "当前版本"}），经过${Array.isArray(knowledge.modifications) ? knowledge.modifications.join("、") : "清洗、分段和检索加工"}。`;
  if (knowledge.url) $("download-data-attributions").href = knowledge.url;
}

void fillConfig().catch(() => {});
void fillCredits().catch(() => { for (const id of ["avatar-attribution", "sticker-attribution-summary", "knowledge-attribution-summary"]) $(id).textContent = "署名信息暂时读不出来，请稍后刷新。"; });
