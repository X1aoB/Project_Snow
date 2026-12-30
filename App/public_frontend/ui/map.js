// Browsing a view never moves anybody, changes the clock or starts a conversation.
import { setImage } from "/modules/native-ios.mjs";
import { h, icon, menu, sheet, loadStyles, loadOptionalModule, segmented } from "/ui/dom.js";
import { artFor } from "/ui/scene.js";

const NAMES = {
  quarters: "宿舍", analyst: "分析员的房间", lounge: "休息区", canteen: "基地餐厅", training: "训练区", archive: "资料室",
  observation: "观景区", medical: "医务室", corridor: "走廊", beach: "海滩", hot_spring: "温泉", arcade: "游戏厅",
  bar: "酒吧", healing: "疗愈中心", park: "公园", street: "商业街", mall: "购物中心", generic: "基地外景",
};

function scenery(host, keys, start, places, person, initialPeriod) {
  const art = host.state.config.scene_art;
  let index = Math.max(0, keys.indexOf(start)), period = initialPeriod || host.currentPeriod();
  const frame = h("div.view-picture"), caption = h("span", { role: "status" });
  const jump = step => { index = (index + step + keys.length) % keys.length; paint(); };
  const select = h("select", { "aria-label": "选择地点", onchange: () => { index = select.selectedIndex; paint(); } },
    keys.map(key => h("option", { value: key }, NAMES[key])));
  const controls = h("div.view-controls", {},
    h("button.ib", { "aria-label": "上一个地点", onclick: () => jump(-1) }, icon("back")),
    h("label.field", {}, icon("pin"), select), caption,
    h("button.ib", { "aria-label": "下一个地点", onclick: () => jump(1) }, icon("chev")));
  const times = h("div.view-times"), here = h("div.view-visitors");
  const root = h("section.view-album", { "aria-label": "基地风景" }, controls, frame, times, here);
  function show() {
    const key = keys[index], picture = artFor(art, key, period);
    const alt = `${NAMES[key]} · ${host.periodNames[period]}`;
    const image = h("img", { alt, decoding: "async" });
    image.onerror = () => {
      if (image.parentNode !== frame) return;
      frame.replaceChildren(h("span", { role: "alert" }, "风景图没能加载。"), h("button.btn.sm", { onclick: show }, "重新加载"));
    };
    frame.replaceChildren(image);
    void setImage(image, picture.src);
  }
  function paint() {
    const key = keys[index];
    select.value = key;
    caption.textContent = `${index + 1} / ${keys.length}`;
    const options = Object.entries(host.periodNames).filter(([time]) => art.places[key].periods.includes(time));
    if (!options.some(([time]) => time === period)) period = options[0][0];
    times.replaceChildren(segmented("风景时段", options, period, next => { period = next; show(); }));
    const people = [...places].filter(([name]) => host.sceneVisualKey(name) === key).flatMap(([, list]) => list);
    here.replaceChildren(...(people.length ? [h("h3", {}, "此刻在这里"), ...people.map(person)] : []));
    host.bindAvatarImages(here);
    show();
  }
  paint();
  return root;
}

export async function openMap(host, start = "", at = "") {
  const [, , { floorPlan }] = await Promise.all([loadStyles("/ui/forms.css"), loadStyles("/ui/floor-plan.css"), loadOptionalModule("/ui/floor-plan.js")]);
  const art = host.state.config?.scene_art;
  const keys = Object.keys(NAMES).filter(key => art?.places?.[key]?.periods?.some(name => Object.hasOwn(host.periodNames, name)));
  const places = new Map();
  for (const character of host.state.characters) {
    const { location, activity } = host.presenceOf(character.character_id);
    if (location) places.set(location, [...(places.get(location) || []), { character, activity }]);
  }
  const visit = character => { box.close(); void host.visitCharacter(character.character_id); };
  const message = character => { box.close(); void host.openCharacter(character.character_id); };
  const contact = (button, character) => menu(button, [
    { label: "去见她", icon: "pin", run: () => visit(character) },
    { label: "发消息", icon: "msg", run: () => message(character) }]);
  const person = ({ character, activity }) => {
    const button = h("button.person", { dataset: { snowCharacter: character.character_id }, "aria-haspopup": "menu",
      onclick: () => contact(button, character) });
    button.innerHTML = host.avatarMarkup(character);
    button.append(h("span", {}, h("b", {}, character.display_name), h("small", {}, activity)));
    return button;
  };
  const events = new Map();
  if (host.hasActivities?.()) {
    const [{ ensureBook, readBook }, { nearby }] = await Promise.all([import("/modules/activity-journal.js"), import("/ui/activity-parts.js"), loadStyles("/ui/activities.css")]);
    try {
      await ensureBook(host);
      for (const item of nearby(host, readBook(host))) events.set(item.zone, item);
    } catch { /* Maps and character shortcuts stay available without the notebook. */ }
  }
  const plan = floorPlan(host, NAMES, places, {
    events, encounter: event => { box.close(); void host.openActivities({ event }); },
    at, scenery: { contact, visit, message,
      invite: (date, preset) => { box.close(); void host.openActivities({ date, preset }); },
      portraitFinder: host.hasActivities?.(),
      thumbnail: key => host.hasActivities?.() && artFor(art, key, host.currentPeriod()),
      has: key => keys.includes(key),
      periods: key => Object.entries(host.periodNames).filter(([time]) => art?.places?.[key]?.periods?.includes(time)),
      open(key, period) {
        tabs.show("art");
        switchTo("art", key, period);
        tabs.querySelector('[aria-checked="true"]').focus();
      } }
  });
  let album;
  function switchTo(mode, key = "", period = "") {
    const viewing = mode === "art";
    if (viewing && (!album || key)) {
      album?.remove();
      album = scenery(host, keys, key, places, person, period);
      box.body.append(album);
    }
    plan.hidden = viewing;
    if (album) album.hidden = !viewing;
    box.dialog.dataset.mapMode = mode;
    box.body.scrollTop = 0;
    box.dialog.querySelector(".sheet-head p").textContent = viewing ? "切换时段只改变画面，不影响她们的日程。" : note;
  }
  const note = places.size ? host.periodNames[host.currentPeriod()] + " · " + (host.here?.() ? "你在" + host.here() : "选择地点，或直接找人") : "日程暂未就绪，仍可查看基地布局。";
  const first = keys.includes(start) ? "art" : "people";
  const tabs = keys.length ? segmented("地图内容", [["people", "找她们"], ["art", "看风景"]], first, switchTo) : null;
  const box = sheet({ title: "基地地图", note, className: "wide map-sheet", body: [tabs, plan], onclose: plan.dispose });
  box.dialog.toggleAttribute("data-event", Boolean(plan.querySelector(".zone-open")));
  host.bindAvatarImages(plan);
  switchTo(first, start);
}
