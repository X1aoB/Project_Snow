import { h } from "/ui/dom.js";

// The licence asks for the source to be named. The owner wants it out of sight, so it stands only under 「隐私与关于」.
export function credit() {
  const link = (href, title) => h("a", { href, target: "_blank", rel: "noopener noreferrer" }, title);
  return h("small.heim-attribution", {}, "真实天气资料来自 ", link("https://open-meteo.com/", "Open-Meteo"),
    "（", link("https://creativecommons.org/licenses/by/4.0/", "CC BY 4.0"), "），已转为中文描述并用于生成内容。");
}
