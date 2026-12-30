// The address belongs to the room. Corridors, footprints, labels and hit areas
// adapt together. No coordinates are stored in a character's timetable.
import { h, icon, sheet } from "/ui/dom.js";
import { slideSelection } from "/ui/interaction.js";

const MAIN = [
  ["archive", "B-02", 48, 59, 240, 188],
  ["observation", "B-01", 303, 47, 294, 200],
  ["medical", "B-07", 612, 59, 240, 188],
  ["corridor", "B-08", 48, 263, 804, 86],
  ["quarters", "B-03", 48, 365, 189, 196],
  ["lounge", "B-04", 253, 365, 189, 196],
  ["canteen", "B-05", 458, 365, 189, 196],
  ["training", "B-06", 663, 365, 189, 196],
];
const ANNEX = [
  ["hot_spring", "E-01", 38, 50, 224, 159],
  ["healing", "E-02", 285, 50, 232, 159],
  ["park", "E-03", 573, 50, 284, 215],
  ["arcade", "E-04", 38, 258, 185, 137],
  ["mall", "E-05", 245, 258, 272, 137],
  ["street", "E-06", 38, 420, 479, 135],
  ["bar", "E-07", 573, 290, 144, 143],
  ["generic", "EXT", 737, 290, 120, 143],
  ["beach", "E-08", 573, 456, 284, 123],
];

// Follow the shared walkway instead of drawing across neighbouring rooms.
// Every narrow room gets at least a quarter of the width. The entrance and two
// crosswalks connect both wings, including a direct path to the centre hall.
const COMPACT = {
  archive: [42,51,242,166], observation: [304,42,292,175], medical: [616,51,242,166],
  lounge: [42,239,325,138], corridor: [391,239,467,138],
  quarters: [42,399,256,165], canteen: [318,399,266,165], training: [608,399,250,165],
  hot_spring: [28,34,258,163], healing: [306,34,262,163], park: [592,34,280,163],
  arcade: [28,222,224,177], mall: [272,222,296,177], street: [592,222,280,177],
  bar: [28,424,258,160], generic: [306,424,262,160], beach: [592,424,280,160]
};
function footprint(item, compact) {
  return compact ? [item[0], item[1], ...COMPACT[item[0]]] : item;
}
const APPROACH = {
  hot_spring: [234,150,214], healing: [234,401,214], park: [277,715,270],
  arcade: [409,130,400], mall: [409,381,400], street: [409,381,415],
  bar: [443,645,438], generic: [443,797,438], beach: [443,715,451],
};
function trace(art, key, compact) {
  art.querySelector(".wayfinding")?.remove();
  const route = el(art, "g", { class: "wayfinding" });
  const outside = Object.hasOwn(APPROACH, key);
  const area = outside ? null : MAIN.find(item => item[0] === key);
  let [turn, cx, cy] = outside ? APPROACH[key] : key === "corridor" ? [353,450,353]
    : [339, area[2] + area[4] / 2, area[3] === 365 ? 360 : 252];
  let path = (outside ? "M546 610" : "M450 582") + `V${turn}H${cx}V${cy}`;
  if (compact) {
    const [x,y,w,h] = COMPACT[key], top = y < 200, bottom = y > 380;
    const east = outside ? 580 : 596, mid = outside ? 580 : 379;
    const lower = outside ? 412 : 388, upper = outside ? 210 : 228;
    cx = x + w / 2;
    cy = bottom ? y - 4 : y + h + 4;
    path = `M${east} 611V${lower}` + (top ? `H${mid}V${upper}` : "") + `H${cx}V${cy}`;
  }
  const trail = line(route, path, "trail");
  trail.setAttribute("pathLength", "1");
  el(route, "circle", { cx, cy, r: 9, class: "lamp-glow" });
  el(route, "circle", { cx, cy, r: 5, class: "lamp" });
}

// Deliberately thin furniture, doors, railings and vegetation leave space for names and portraits.
const DETAIL = {
  archive: "M5 6h112v12H5zM6 12h110M8 25h64v11H8zM8 43h64v11H8zM8 61h64v11H8zM20 25v11m24 7v11m16 7v11M86 29h29v41H86zM90 49h21M82 33v12m0 9v12m37-33v12m0 9v12",
  observation: "M2 63Q60 4 118 63M7 68Q60 15 113 68M14 73Q60 28 106 73M17 49l5 6m15-17 3 7m44-7-3 7m23 4-5 6M55 37l23-19-6-8-23 19zM55 33 43 43m20-13 16 15m-14-14-4 31m3-23L48 60M47 68h30",
  medical: "M32 3h12v14h14v12H44v14H32V29H18V17h14zM70 7h46v25H70zM81 7v25M87 11h23v17H87zM70 43h46v25H70zM81 43v25M87 47h23v17H87zM62 15v43m-8-1h13",
  quarters: "M8 10h42v58H8zM12 15h15v9H12zM31 15h15v9H31zM8 31h42M69 10h42v58H69zM73 15h15v9H73zM92 15h15v9H92zM69 31h42M53 10h13v21H53zM59 15v10m-5-5h10",
  lounge: "M15 18h76v14H30v33H15zM15 18v-8h85v23H91M15 10H6v62h24v-7M37 18v14m26-14v14m-48 14h15M46 43h41v21H46zM100 45h14v24h-14zM53 51h12v7H53z",
  canteen: "M11 11h40v24H11zM22 8V5h17v3m0 30v3H22v-3M69 11h40v24H69zM80 8V5h17v3m0 30v3H80v-3M11 51h98v14H11zM29 51v14m19-14v14m22-14v14m20-14v14M18 70h23m34 0h26",
  training: "M5 12h110v53H5zM23 20H16v36h7m74-36h7v36h-7M60 12v53m-20-26a20 20 0 1 0 40 0a20 20 0 1 0-40 0m11 0a9 9 0 1 0 18 0a9 9 0 1 0-18 0M34 39h52",
  corridor: "M1 40h118M20 30l10 10-10 10m28-20 10 10-10 10m28-20 10 10-10 10",
  hot_spring: "M8 50a52 19 0 1 0 104 0a52 19 0 1 0-104 0M15 50q45 26 90 0M36 46c-15-12 12-23-3-34m28 34c-15-12 12-23-3-34m28 34c-15-12 12-23-3-34",
  healing: "M60 69C-5 70 14 12 14 12q34 0 46 57M60 69Q21 32 60 5q39 27 0 64M60 69q12-57 46-57s19 58-46 57M60 64V28",
  park: "M6 62h45V48h19v14h43M15 75h90M13 37l13-29 13 29H13zm13 0v14m52-15a16 16 0 1 0 32 0a16 16 0 1 0-32 0M94 36v18M60 38a14 14 0 1 0 0-28a14 14 0 1 0 0 28M60 20v21",
  arcade: "M4 65 14 8h37l5 57H4zm9-27h34l-2-23H18zM10 48h40M65 65l8-57h37l6 57H65zm8-27h34l-2-23H78zM70 48h40M23 43h7m53 0h7",
  mall: "M6 69V27L20 7h80l14 20v42zM6 27h108M15 36h26v22H15zM79 36h26v22H79zM49 69V36h22v33M60 37v31M31 7l-9 20m27-20-3 20m25-20 3 20m16-20 8 20",
  street: "M2 25h116M2 51h116M7 17h29V4H7zM46 17h34V4H46zM7 72h47V59H7zM65 72h47V59H65zM11 38h14m20 0h14m20 0h14M100 30v15m6-15v15m6-15v15",
  bar: "M10 30q50-36 100 0l-4 14q-46-32-92 0zM60 42a8 8 0 1 0 0 16a8 8 0 1 0 0-16M26 51a8 8 0 1 0 0 16a8 8 0 1 0 0-16M94 51a8 8 0 1 0 0 16a8 8 0 1 0 0-16",
  beach: "M4 43q14-15 28 0t28 0 28 0 28 0M4 62q14-15 28 0t28 0 28 0 28 0M25 24h70M42 24a18 18 0 1 1 36 0",
  generic: "M6 64l33-42 17 22 18-30 40 50zM26 39l14 4 5-12M62 34l13-4 11 8",
};
const SVG = "http://www.w3.org/2000/svg";
function el(parent, name, attributes) {
  const node = document.createElementNS(SVG, name);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  parent.append(node);
  return node;
}
const line = (parent, d, type) => el(parent, "path", { d, class: type });
const outline = (x, y, w, height, cut = 17) => `M${x + cut} ${y}h${w - cut * 2}l${cut} ${cut}v${height - cut * 2}l-${cut} ${cut}h-${w - cut * 2}l-${cut} -${cut}v-${height - cut * 2}Z`;
function drawing(root, outside, compact) {
  const art = el(root, "svg", { viewBox: "0 0 900 624", preserveAspectRatio: "none", "aria-hidden": "true", class: "base-ink" });
  const defs = el(art, "defs", {});
  const grid = el(defs, "pattern", { id: "campus-grid", width: 32, height: 32, patternUnits: "userSpaceOnUse" });
  line(grid, "M32 0H0V32", "gridline");
  el(art, "rect", { width: 900, height: 624, fill: "url(#campus-grid)" });
  const hatch = el(defs, "pattern", { id: "campus-hatch", width: 7, height: 7, patternUnits: "userSpaceOnUse" });
  line(hatch, "M0 7 7 0", "hash");
  const tide = el(defs, "linearGradient", { id: "campus-tide", x1: 0, y1: 0, x2: 1, y2: 1 });
  el(tide, "stop", { offset: 0, "stop-color": "var(--room-top)" });
  el(tide, "stop", { offset: 1, "stop-color": "var(--room-edge)" });
  if (compact) {
    const roads = outside ? "M8 210H894M10 412H893M580 610V8M297 8V210M262 210V412M297 412V600" :
      "M22 228H876M22 388H876M596 616V388H379V228M294 228V41M606 228V41M308 388V578";
    if (outside) {
      for (let r = 0; r < 6; r++) line(art, `M${632 + r * 45} 633q-39-74 92-81t190-110`, "coast");
    } else {
      line(art, outline(20, 25, 860, 559, 28), "shell");
      line(art, outline(27, 32, 846, 545, 24), "shell-in");
      line(art, "M304 39Q450 -18 596 39", "glazing");
      line(art, "M571 582v12h50v-12M584 611l12-9 12 9M584 618l12-9 12 9", "gate-arrow");
    }
    line(art, roads, "road");
    line(art, roads, "dash");
  } else if (outside) {
    for (let r = 0; r < 6; ++r) line(art, `M${770 - r * 38} 628q22-55 84-68t60-128`, "coast");
    line(art, "M8 234H545V8M546 610V233M238 238v163M545 409H20M545 277h334M547 443h309M404 234v-29M140 235v-29", "road");
    line(art, "M8 234H545V8M546 610V233M238 238v163M545 409H20M545 277h334M547 443h309", "dash");
  } else {
    line(art, "M418 625v-44h64v44", "road");
    line(art, outline(25, 30, 850, 558, 28), "shell");
    line(art, outline(32, 37, 836, 544, 25), "shell-in");
    line(art, "M298 47Q450 -16 602 47", "glazing");
    line(art, "M58 576h335m114 0h335M65 46h209m353 0h208", "hash");
    line(art, "M20 307H880M450 349v275", "dash");
    for (const x of [168, 450, 732, 142, 348, 552, 758]) {
      const y = [168, 450, 732].includes(x) ? 247 : 349;
      line(art, `M${x - 24} ${y}v16m48 0v-16`, "join");
    }
    for (const [x, y] of [[24, 116], [24, 434], [876, 116], [876, 434]]) {
      line(art, `M${x - 6} ${y}h12v72h-12Z`, "service");
    }
    for (const x of [48, 848]) line(art, `M${x} 278v56`, "gate");
    line(art, "M425 584v13h50v-13M438 613l12-9 12 9M438 620l12-9 12 9", "gate-arrow");
  }
  for (const x of [18, 882]) for (const y of [20, 604]) line(art, `M${x - 5} ${y}h10m-5-5v10`, "calibrate");
  const lights = compact ? (outside ? [[580,210],[580,412],[262,412],[297,210]] : [[379,228],[379,388],[596,388],[606,228]]) :
    outside ? [[545, 234], [545, 410], [545, 278], [545, 443]] : [[53, 30], [847, 30], [53, 588], [847, 588], [425, 588], [475, 588]];
  for (const [x,y] of lights) {
    el(art, "circle", { cx:x, cy:y, r:8, class:"lamp-glow" });
    el(art, "circle", { cx:x, cy:y, r:3.5, class:"lamp" });
  }
  return art;
}

function chamber(art, [key, , x, y, w, height], compact) {
  const g = el(art, "g", { class:"chamber" });
  const cut = key === "corridor" ? 9 : 17;
  const d = `M${x} ${y}h${w - cut}l${cut} ${cut}V${y + height}H${x + 10}l-10-10Z`;
  line(g, d, "room");
  line(g, `M${x + 6} ${y + 21}v-15h28M${x + w - 6} ${y + height - 21}v15h-28`, "bracket");
  line(g, `M${x + w - 78} ${y + 6}h56v7h-56Z`, "service");
  const scale = Math.min(1, (w - 30) / 120, (height - 40) / 78);
  const feature = el(g, "g", { transform: `translate(${x + w - 12 - 120 * scale} ${y + height - 11 - 78 * scale}) scale(${scale})` });
  line(feature, DETAIL[key], "fixture");
  if (key === "corridor" && !compact) {
    line(g, "M94 306H809", "dash");
    for (const arrow of [250, 610]) line(g, `M${arrow} 298l9 8-9 8m12-16 9 8-9 8`, "join");
  } else {
    const hinge = x + w / 2;
    if (compact || y + height === 247 || y === 365) {
      const dy = y >= 365 ? 1 : -1, edge = dy === 1 ? y : y + height;
      line(g, `M${hinge - 22} ${edge}h44`, "door");
      line(g, `M${hinge - 20} ${edge}v${dy * 21}a21 21 0 0 ${dy === 1 ? 0 : 1} 21 ${-dy * 21}M${hinge + 20} ${edge}v${dy * 18}`, "hinge");
    }
  }
  return g;
}

// Empty rooms use the same linework as the plan. Loading a landscape stays opt-in.
function vacantRoom(key, name, scenery) {
  const summary = h("div.vacant-summary");
  const art = el(summary, "svg", { viewBox: "-20 -16 160 110", "aria-hidden": "true" });
  line(art, "M-16 2v-14h20m112 0h20V2m0 74v14h-20M4 90h-20V76", "frame");
  line(art, "M60 -16v10m0 90v10M-20 39h10m140 0h10", "ruler");
  line(art, DETAIL[key], "detail");
  summary.append(h("p", { role: "status" }, "此刻这里没有人。"));
  const times = scenery.periods(key);
  return h("div.vacant-room", {}, summary, times.length ? h("div.vacant-times",
    { role: "group", "aria-label": `按时段看${name}的风景` },
    h("small", {}, "选择时段看风景"),
    times.map(([value, label]) => h("button", { onclick: () => scenery.open(key, value),
      "aria-label": `查看${name}的${label}风景` }, label))) : null);
}

export function floorPlan(host, names, places, { scenery, at = "", events = new Map(), encounter }) {
  const rooms = new Map([...MAIN, ...ANNEX].map(([key, code]) => [key, { key, code, people: [] }]));
  const zoneOf = place => {
    const key = host.sceneVisualKey(place);
    return key === "analyst" ? "quarters" : rooms.has(key) ? key : "generic";
  };
  const people = [];
  for (const [location, list] of places) {
    const room = rooms.get(zoneOf(location));
    for (const { character, activity } of list) {
      const person = { character, activity, location, room };
      room.people.push(person);
      people.push(person);
    }
  }
  const narrow = window.matchMedia("(max-width: 559px), (max-height: 450px), (max-width: 820px) and (orientation: landscape)");
  const outside = key => ANNEX.some(row => row[0] === key);
  const busiest = deck => deck.map(([key]) => rooms.get(key)).sort((a,b) => b.people.length - a.people.length)[0];
  const here = host.here?.();
  const start = at ? rooms.get(zoneOf(at)) : null;
  let active = start || (here && rooms.get(zoneOf(here))) || busiest(MAIN);
  let focus = "";
  const slots = new Map(), board = h("div.base-plan", { "aria-label": "房间平面图", role: "group" });
  const inspector = h("section.base-inspector", { "aria-label": "当前地点" });
  const selector = h("select", { "aria-label": "定位角色", onchange: () => {
    const person = people.find(item => item.character.character_id === selector.value);
    if (person) select(person.room, person.character.character_id);
    else select(active);
  } }, h("option", { value:"" }, "定位角色"),
    people.sort((a,b) => a.character.display_name.localeCompare(b.character.display_name, "zh-CN")).map(({ character, location }) =>
      h("option", { value: character.character_id }, `${character.display_name} · ${location}`)));
  const switchDeck = (text, deck) => h("button", {
    onclick: () => select(busiest(deck)) }, text, h("span", {}, deck.reduce((n, [id]) => n + rooms.get(id).people.length, 0)));
  const main = switchDeck("主楼", MAIN), annex = switchDeck("外区", ANNEX);
  const tabs = h("div.floor-tabs", { role: "group", "aria-label": "选择区域" }, main, annex);
  const locateText = h("span", {}, "定位角色");
  const destinations = new Map();
  if (scenery.portraitFinder) for (const item of host.movementCatalog()) {
    const zone = item.location_id === "character_room" ? "quarters" : host.sceneVisualKey(item.display_name || item.location_name || item.name);
    if (zone !== "generic" && !destinations.has(zone)) destinations.set(zone, item.location_id);
  }
  function finder(destination = "") {
    const list = h("div.map-roster");
    const empty = h("p.empty", { hidden:true }, "没有找到，试试名字或地点。");
    const search = h("input", { type: "search", "aria-label": "查找角色或地点", placeholder: "输入名字或地点", autocomplete:"off",
      oninput: () => {
        const term = search.value.toLowerCase().trim();
        for (const node of list.children) node.hidden = !node.dataset.index.includes(term);
        empty.hidden = !!list.querySelector("button:not([hidden])");
      },
      onkeydown: event => {
        if (event.key !== "Enter" || event.isComposing || event.keyCode === 229) return;
        const matches = list.querySelectorAll("button:not([hidden])");
        if (matches.length === 1) { event.preventDefault(); matches[0].click(); }
        else matches[0]?.focus();
      }
    });
    const dialog = sheet({ title: destination ? "想和谁去" + names[destination] + "？" : "定位角色", className:"map-lookup",
      body: [h("label.field", {}, icon("search"), search), list, empty] });
    for (const person of people) {
      const node = personButton(person);
      node.removeAttribute("aria-haspopup");
      node.dataset.index = (person.character.display_name + " " + person.location + " " + names[person.room.key]).toLowerCase();
      node.onclick = () => {
        dialog.close();
        if (destination) return scenery.invite(person.character.character_id, destinations.get(destination));
        select(person.room, person.character.character_id);
        board.closest(".sheet-body")?.scrollTo({ top:0 });
      };
      list.append(node);
    }
    host.bindAvatarImages(list);
    if (!narrow.matches) search.focus({ preventScroll:true });
  }
  const tools = h("div.plan-nav", {}, tabs, scenery.portraitFinder ? h("button.field.map-locate", {
    "aria-label":"定位角色", "aria-haspopup":"dialog", onclick:() => finder() }, icon("search"), locateText) : h("label.field", {}, icon("search"), selector));
  const legend = h("div.base-legend", {}, h("span", {}, h("i"), "有人"), h("span", {}, h("i.chosen"), "已选"),
    events.size && h("span", {}, icon("star", true), "偶遇") || null,
    h("span.base-total", {}, icon("users"), `${people.length} / ${host.state.characters.length} 人`));
  const PREF = "project-snow-public:map-landscape";
  let photo = host.localPreferences?.getItem(PREF) !== "off" && !navigator.connection?.saveData;
  const mode = h("button.link.map-layer", { "aria-label":"地图场景", "aria-pressed":String(photo), onclick: () => {
    photo = !photo;
    host.localPreferences?.setItem(PREF, photo ? "on" : "off");
    changeMode();
  } }, icon("eye"), h("span"));
  function changeMode() {
    mode.setAttribute("aria-pressed", String(photo));
    mode.querySelector("span").textContent = photo ? "切到线稿" : "显示场景";
    for (const { room, box } of slots.values()) {
      box.querySelector(".room-tint")?.remove();
      const picture = photo && room.people.length && scenery.thumbnail(room.key);
      if (!picture || room.key === "corridor" && !narrow.matches) continue;
      const img = h("img", { alt: "", decoding:"async", loading:"lazy", fetchPriority:"low",
        style:{ "object-position": picture.focus }, onerror: () => img.parentElement?.remove(),
        onload: () => img.parentElement?.classList.add("ready"), src:picture.src });
      box.prepend(h("span.room-tint", { "aria-hidden":"true" }, img));
    }
  }
  if (scenery.portraitFinder && [...rooms.keys()].some(k => scenery.thumbnail(k))) {
    legend.querySelector(".base-total").replaceWith(mode);
  }
  const figure = h("div.base-figure", {}, board, legend);
  const personButton = ({ character, location, activity }) => {
    const id = character.character_id;
    const button = h("button.person", { "aria-label": `${character.display_name}，${location}，${activity || "在这里"}`,
      "aria-haspopup": "menu", dataset: { snowCharacter: id, focus: String(focus === id) } });
    button.innerHTML = host.avatarMarkup(character);
    button.append(h("span", {}, h("b", {}, character.display_name), h("small", {}, [location, activity].filter(Boolean).join(" · "))), icon("chev"));
    return button;
  };
  function draw() {
    const more = outside(active.key);
    const previous = tabs.querySelector('[aria-pressed="true"]');
    main.setAttribute("aria-pressed", String(!more));
    annex.setAttribute("aria-pressed", String(more));
    slideSelection(tabs, previous, more ? annex : main);
    board.replaceChildren();
    board.dataset.floor = more ? "annex" : "main";
    const art = drawing(board, more, narrow.matches);
    board.dataset.compact = String(narrow.matches);
    slots.clear();
    for (const item of more ? ANNEX : MAIN) {
      const area = footprint(item, narrow.matches);
      const [key, code, x, y, w, height] = area;
      const room = rooms.get(key), group = chamber(art, area, narrow.matches), count = room.people.length;
      const title = key === "generic" ? "基地外" : names[key];
      const box = h("button.base-zone", { style: { left: `${x/9}%`, top: `${y/6.24}%`, width: `${w/9}%`, height: `${height/6.24}%` },
        dataset: { room: key }, "aria-label": `${code} ${title}，${count} 人${events.has(key) ? "，有偶遇" : ""}`, onclick: () => select(room) },
        events.has(key) && h("span.zone-event", { title: "此处有偶遇", "aria-hidden":"true" }, icon("star", true)),
        h("span.room-name", {}, h("small", {}, code), h("b", {}, title)), h("span.room-faces", { "aria-hidden":"true" }));
      group.dataset.busy = box.dataset.busy = String(Boolean(count));
      const hover = value => { group.dataset.hover = String(value); };
      for (const start of ["pointerenter","focus"]) box.addEventListener(start, () => hover(true));
      for (const stop of ["pointerleave","blur"]) box.addEventListener(stop, () => hover(false));
      board.append(box);
      slots.set(key, { room, group, box });
    }
    changeMode();
  }
  function select(room, characterId = "") {
    active = room;
    focus = characterId;
    selector.value = focus;
    locateText.textContent = focus ? host.characterById(focus)?.display_name || "定位角色" : "定位角色";
    if (!slots.has(room.key)) draw();
    trace(slots.get(room.key).group.ownerSVGElement, room.key, narrow.matches);
    for (const { room: item, group, box } of slots.values()) {
      const selected = item === room;
      box.setAttribute("aria-pressed", String(selected));
      group.dataset.active = String(selected);
      const stamp = selected ? focus : "";
      if (box.dataset.stamp !== stamp) {
        box.dataset.stamp = stamp;
        const holder = box.querySelector(".room-faces"), people = [...item.people];
        if (stamp) people.sort((a,b) => Number(b.character.character_id === stamp) - Number(a.character.character_id === stamp));
        const pins = people.slice(0, 3).map(({ character }) => {
          const pin = h("span.room-pin");
          pin.innerHTML = host.avatarMarkup(character, { priority: true });
          return pin;
        });
        holder.replaceChildren(...pins);
        if (people.length) holder.append(h("span.room-count", {}, people.length));
        host.bindAvatarImages(holder);
      }
    }
    const { key, people, code } = room;
    const choices = [key, ...(key === "quarters" ? ["analyst"] : [])].filter(k => scenery.has(k));
    const actions = (!people.length && key !== "quarters" ? [] : choices).map(k =>
      h("button.link", { "aria-label": `看${names[k]}的风景`, onclick: () => scenery.open(k) },
        icon("eye"), k === "analyst" ? "我的房间" : "看风景"));
    if (destinations.has(key)) {
      actions.push(h("button.link.map-date", { "aria-label": "约她到" + names[key], "aria-haspopup": "dialog",
        onclick: () => finder(key) }, icon("heart"), people.length ? "邀约" : "约她来这里"));
    }
    const sorted = [...people].sort((a,b) => Number(b.character.character_id === focus) - Number(a.character.character_id === focus));
    const deck = h("div.base-visitors", {}, sorted.map(person => {
      const node = personButton(person);
      node.onclick = () => scenery.contact(node, person.character);
      if (!scenery.portraitFinder) return node;
      const id = person.character.character_id;
      const call = (key, label, run) => h("button.ib", { title: label, "aria-label": label + " · " + person.character.display_name,
        onclick:() => run(person.character) }, icon(key));
      return h("div.map-visitor", { dataset: { located: focus === id } }, node,
        call("msg","发消息",scenery.message), call("pin","去见她",scenery.visit));
    }));
    // The old engines have no :has(), so the layout is told what the panel holds.
    const event = events.has(key);
    if (actions.length) inspector.dataset.links = actions.length;
    else delete inspector.dataset.links;
    inspector.toggleAttribute("data-date", destinations.has(key));
    inspector.toggleAttribute("data-event", event);
    inspector.closest("dialog")?.toggleAttribute("data-event", event);
    inspector.replaceChildren(
      h("header", {}, h("div", {}, h("small", {}, code), h("h3", {}, key === "generic" ? "基地外" : names[key])),
        people.length ? h("span", { role:"status" }, `${people.length} 人在这里`)
          : h("span", {}, `当前 · ${host.periodNames[host.currentPeriod()]}`)),
      ...(actions.length ? [h("div.room-landscape", {}, actions)] : []),
      ...(event ? [h("button.zone-open", { onclick: () => encounter(events.get(key)) }, icon("star", true),
        h("span", {}, h("small", {}, "偶遇 · " + host.characterById(events.get(key).cid).display_name), h("b", {}, events.get(key).title)), icon("chev"))] : []),
      people.length ? deck : vacantRoom(key, names[key], scenery));
    host.bindAvatarImages(inspector);
  }
  draw();
  select(active);
  const layout = () => { draw(); select(active, focus); };
  narrow.addEventListener("change", layout);
  const root = h("div.campus", {}, tools, figure, inspector);
  root.dispose = () => narrow.removeEventListener("change", layout);
  return root;
}
