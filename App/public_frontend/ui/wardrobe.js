import { setImage } from "/modules/native-ios.mjs";
import { h, icon, loadStyles, sheet, toast } from "/ui/dom.js";
import { placePortrait } from "/modules/character-stage/framing.mjs";

const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
const title = item => item?.title || "病号服";
const cues = [
  ["靠近", "gentle_smile", "lean_in"],
  ["惊讶", "surprised", "startle"],
  ["后退", "confused", "recoil"],
  ["颤动", "concerned", "tremble"],
  ["微笑", "happy", "none"],
  ["还原", "", "none"],
];

// The curtain is above the drawer and the preview dialog. Dismissal, resize
// and rapid clicks never leave an overlay or a second active renderer behind.
async function change(host, apply) {
  const level = host.stageMotionTier();
  if (level === "off") return apply();
  const curtain = h("dialog.fitting-curtain", { "aria-label": "少女换装中", dataset: { level } },
    h("div.drape.left"), h("div.drape.right"),
    h("div.fitting-sign", { role: "status" }, icon("outfit"), h("b", {}, "少女换装中"), h("span", {}, h("i"), h("i"), h("i"))));
  curtain.oncancel = event => event.preventDefault();
  document.body.append(curtain);
  try {
    curtain.showModal();
    const quick = level === "light";
    await pause(quick ? 110 : 345);
    const saved = apply();
    await pause(quick ? 180 : 515);
    curtain.classList.add("lifting");
    await pause(quick ? 120 : 415);
    return saved;
  } finally {
    curtain.close();
    curtain.remove();
  }
}

export async function openWardrobe(host, character, initial, { active, wear: saveOutfit, fromGuide, expression = "neutral" }) {
  const rack = host.wardrobe(), id = character.character_id;
  const looks = rack?.list(id);
  if (!looks?.length || document.querySelector(".wardrobe-sheet[open]")) return;
  await loadStyles("/ui/wardrobe.css");
  if (!active() || document.querySelector(".wardrobe-sheet[open]")) return;
  const original = await host.homePortrait(character, {original:true});
  if (!active() || document.querySelector(".wardrobe-sheet[open]")) return;
  let picked = initial || rack.current(id), stage, generation = 0, changing = false, turn = 0, reset, pose = expression;
  const animated = !!host.state.config.group_chat?.features?.spine &&
    host.state.featurePreferences.dynamicPortraits !== false && host.stageMotionTier() !== "off";
  const originalThumb = rack.neutralImage(id, "thumbnail") || original;
  const url = (item, thumb) => item ? rack.image(item, thumb) : thumb ? originalThumb : original;
  const mirror = h("div.fitting-mirror", { "aria-hidden": "true" });
  const label = h("b"), description = h("span"), feedback = h("p.fit-hint", {role:"status"});
  const fit = h("button.btn.primary", {onclick: () => void wear()});
  const play = h("button.btn.sm.glass", {hidden:true, onclick: demonstrate});
  const status = h("div.fit-caption", {}, h("div", {}, label, description), play);
  const display = h("div.fit-display", {}, h("div.fitting-orbit"), mirror, status);
  const buttons = [null, ...looks].map(item => {
    const name = title(item), variant = item && item.armor !== name;
    const small = h("img", {alt:"", decoding:"async", hidden:true});
    if (url(item, true)) {
      placePortrait(small, id, item?.id, "fitting");
      small.onload = () => { small.hidden = false; };
      void setImage(small, url(item, true));
    }
    const button = h("button.outfit", { "aria-label": variant ? `${item.armor} · ${name}` : name, onclick: () => {
      if (picked === item || changing) return;
      picked = item;
      void present();
    } },
      h("span.outfit-tile", {}, small), h("span.outfit-name", {}, h("b", {}, name),
        variant && h("small.fit-base", {}, item.armor), h("small.fit-on", { hidden: true }, "已穿戴")), icon("check"));
    return {item, button};
  });
  const rail = h("div.fit-list", {role:"group", "aria-label":"选择装束"}, buttons.map(row => row.button));
  const box = sheet({ title: `${character.display_name}的衣橱`, className: "wide wardrobe-sheet",
    note: "见面和小聚时穿戴，只在这台设备生效。",
    body: [h("div.fitting", {}, display, rail)],
    foot: [feedback, h("button.btn", {onclick: () => box.close()}, "返回"), fit], onclose: clear });
  function clear() {
    ++generation;
    clearTimeout(reset);
    stage?.dispose();
    stage = null;
  }
  function refresh() {
    for (const {item, button} of buttons) {
      button.setAttribute("aria-pressed", String(picked === item));
      button.setAttribute("aria-current", String(item === rack.current(id)));
      button.querySelector(".fit-on").hidden = item !== rack.current(id);
    }
    fit.textContent = picked === rack.current(id) ? "已穿戴" : picked ? "穿戴这套" : "换回病号服";
    fit.disabled = changing || picked === rack.current(id);
    label.textContent = title(picked);
    description.textContent = picked && picked.armor !== picked.title ? `${picked.armor} · 时装` : picked ? "装甲" : "初始装束";
  }
  function demonstrate() {
    if (!stage || changing) return;
    const [, expressionState, stageMotion] = cues[turn++ % cues.length];
    clearTimeout(reset);
    pose = expressionState || expression;
    mirror.dataset.expression = pose;
    stage.present({requestId:"fit-" + turn, expressionState:pose, stageMotion, live:true});
    play.textContent = `试动作 · ${cues[turn % cues.length][0]}`;
    reset = setTimeout(() => stage?.present({requestId:"fit-rest-" + turn, expressionState:pose, live:false}), 1550);
  }
  async function present() {
    clear();
    const current = generation, item = picked;
    const valid = () => generation === current && box.dialog.open;
    mirror.dataset.expression = pose;
    refresh();
    feedback.textContent = "";
    play.hidden = true;
    play.textContent = `试动作 · ${cues[turn % cues.length][0]}`;
    const image = h("img", {alt:"", decoding:"async", hidden:true});
    const actor = h("div.fit-actor");
    placePortrait(image, id, item?.id, "fitting");
    mirror.replaceChildren(image, actor);
    mirror.dataset.ready = "false";
    let picture = false;
    const show = () => {
      if (!valid()) return;
      picture = true;
      fit.disabled = changing || item === rack.current(id);
      feedback.textContent = "";
    };
    fit.disabled = true;
    if (url(item)) {
      image.onload = () => { if (valid()) { image.hidden = false; show(); } };
      image.onerror = () => { if (valid() && !picture) feedback.textContent = "静态预览没有载入。"; };
      void setImage(image, url(item));
    } else if (!item) {
      actor.innerHTML = host.avatarMarkup(character);
      host.bindAvatarImages(actor);
      show();
    }
    if (!animated) return;
    try {
      const { mountSingleStage } = await import("/modules/character-stage/product.mjs");
      if (!valid()) return;
      stage = mountSingleStage(actor, { characterId:id, framing:"fitting", wardrobe:rack.preview(id, item),
        mobile:matchMedia("(max-width: 600px), (pointer: coarse)").matches,
        onStatus: ({renderer, reason}) => {
          if (!valid()) return;
          const ready = renderer === "dynamic";
          mirror.dataset.ready = String(ready);
          play.hidden = !ready;
          if (ready) show();
          else if (["resource_failure","memory_budget","webgl_lost"].includes(reason))
            feedback.textContent = picture ? "动态立绘暂不可用，已显示静态预览。" : "装束没有加载出来，请重新选择。";
        } });
      stage.present({ requestId:"fit", expressionState:pose, live:false });
    } catch {
      if (valid()) feedback.textContent = picture ? "已切换到静态预览。" : "装束没有加载出来，请重新选择。";
    }
  }
  async function wear() {
    if (changing || fit.disabled || !box.dialog.open) return;
    const choice = picked;
    changing = true;
    fit.disabled = true;
    try {
      const saved = await change(host, () => {
        if (!box.dialog.open) throw Error("wardrobe_closed");
        const ok = saveOutfit(choice);
        if (!fromGuide && host.currentThread()?.channel === "in_person") {
          clear();
          box.close();
          host.closeDrawers();
        } else refresh();
        return ok;
      });
      if (!saved) toast("本次已换装，浏览器没有保存这次选择。");
      else if (box.dialog.open) feedback.textContent = `已换上${choice && choice.armor !== choice.title ? choice.armor + " · " : ""}${title(choice)}。`;
    } catch { toast("没有更换成功，请回到她的资料卡重试。"); }
    finally { changing = false; if (box.dialog.open) refresh(); }
  }
  void present();
  const selected = rail.querySelector('[aria-pressed="true"]');
  if (selected) rail.scrollTop = Math.max(0, selected.offsetTop - rail.offsetTop - rail.clientHeight + selected.offsetHeight + 4);
}
