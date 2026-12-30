import { conversationPoses, costumeMotion } from "./costume-poses.mjs";
// Both catalogs contain hash-bound data only. A preview URL can never be
// selected on a public host. Released looks only use the versioned same-origin path.
import { createAssetSource, verifiedBytes } from "./resources.mjs";

const BASE = /^\/_local\/wardrobe\/(\d{4}\.\d{2}\.\d{2}\.\d{1,4})\/$/;
const CID = /^[0-9a-f]{12}$/;
const ID = /^look-[a-z0-9-]{1,36}$/;
const KEY = "project-snow-public:wardrobe:1:";
const RELEASE = /^\/wardrobe\/(\d{4}\.\d{2}\.\d{2}\.\d{1,4})\/$/;
const localPath = value => (["localhost", "snow-feedback.localhost", "127.0.0.1", "[::1]"].includes(location.hostname)
  || (location.port && location.hostname === `snow-preview-${location.port}.localhost`)) && BASE.test(value);
export const hasLocalWardrobe = config => (config?.local_connected === true || config?.offline_preview === true) && localPath(config.local_wardrobe?.base);

function checked(file, format) {
  if (!/^[0-9a-f]{64}$/.test(file?.sha256) || file.path !== `objects/${file.sha256}.${format}`
      || !Number.isSafeInteger(file.bytes) || file.bytes < 1 || file.bytes > 16 * 1024 * 1024)
    throw Error("wardrobe_object");
  return file;
}
async function json(root, ref, signal) {
  const raw = await verifiedBytes(root, checked(ref, "json"), signal);
  return JSON.parse(new TextDecoder().decode(raw));
}
export async function loadLook(root, item, characterId, tier, signal) {
  const url = new URL(root);
  if (url.origin !== location.origin || url.username || url.password || url.search || url.hash ||
      !(RELEASE.test(url.pathname) || localPath(url.pathname))) throw Error("wardrobe_origin");
  const definition = await json(root, item.asset, signal);
  const variant = definition.variants?.[tier];
  if (definition.characterId !== characterId || !CID.test(characterId) || tier !== 2048 || !variant)
    throw Error("wardrobe_identity");
  for (const file of [definition.mapping, definition.skeleton, definition.reaction, variant.geometry]) checked(file, "json");
  checked(variant.atlas, "atlas");
  checked(variant.texture, variant.texture.mediaType === "image/webp" ? "webp" : "png");
  // Costume mappings use their own rig. Only the reviewed inventory is served on a release host.
  const source = createAssetSource({root, characters: [definition], allowDraft: true});
  try {
    const [asset, reaction] = await Promise.all([source.load(characterId, tier, signal), json(root, definition.reaction, signal)]);
    if (reaction.entry?.characterId !== characterId || reaction.entry.gameId !== definition.gameId)
      throw Error("wardrobe_reaction_identity");
    // The renderer holds its own decoded textures. Do not pin another full byte cache per actor.
    delete asset.cache;
    const motionGain = costumeMotion(item.id, asset.skeleton, reaction.entry);
    return {...asset, localCostume:true, lookId:item.id, motionGain,
      mapping:conversationPoses(asset.mapping, asset.gameId, item.id),
      loadReaction: async () => motionGain ? reaction : null};
  } finally { source.dispose(); }
}

// The manifest is shared static data. Only the later readWardrobe call may
// resolve the selected looks from the active account's storage.
const catalogues = new WeakMap();
export function warmWardrobe(config) {
  if (config?.wardrobe && !catalogues.has(config)) {
    const pending = catalogue(config);
    catalogues.set(config, pending);
    pending.catch(() => {}); // Consume this exact attempt once, including errors.
  }
}
async function catalogue(config, signal) {
  const local = hasLocalWardrobe(config);
  const {base, manifest} = (local ? config.local_wardrobe : config?.wardrobe) || {};
  const match = typeof base === "string" && (local ? BASE : RELEASE).exec(base);
  if (!match) throw Error("wardrobe_not_local");
  const root = new URL(base, location.origin).href;
  const catalog = await json(root, manifest, signal);
  return {root, catalog, version:match[1]};
}

export async function readWardrobe(config, storage, signal) {
  const pending = !signal && catalogues.get(config);
  catalogues.delete(config);
  const {root, catalog, version} = await (pending || catalogue(config, signal));
  const all = new Map(), selected = new Map(), keys = new Set(), previews = new Map();
  if (catalog.schema !== "snow.local-wardrobe/1" || catalog.version !== version ||
      Object.keys(catalog.characters).length !== 22) throw Error("wardrobe_catalog");
  for (const [cid, outfits] of Object.entries(catalog.characters)) {
    if (!CID.test(cid) || !Array.isArray(outfits) || outfits.length < 1 || outfits.length > 32)
      throw Error("wardrobe_character");
    for (const look of outfits) {
      if (!ID.test(look.id) || keys.has(look.id) ||
          [look.title, look.armor].some(v => typeof v !== "string" || !v.trim() || v.length > 26))
        throw Error("wardrobe_look");
      keys.add(look.id);
      checked(look.asset, "json");
      checked(look.still, "webp");
      checked(look.thumbnail, "webp");
    }
    // Older catalogs have no neutral thumbnails. Never substitute an outfit
    // for the original look or accept a URL outside this verified catalog.
    const images = catalog.previews?.[cid];
    if (images) {
      const sizes = new Map();
      for (const name of ["face", "portrait", "thumbnail"]) sizes.set(name, root + checked(images[name], "webp").path);
      previews.set(cid, sizes);
    }
    all.set(cid, outfits);
    const preferred = storage.getItem(KEY + cid);
    const item = outfits.find(v => v.id === preferred);
    if (item) selected.set(cid, item);
  }
  // Retain the verified owner and id, never a preview or a label modified
  // by the UI. Old gateways and local catalogues have no dialogue contract.
  const released = hasLocalWardrobe(config) ? null : config.wardrobe;
  const ids = new Map([...all].flatMap(([cid, looks]) => looks.map(look => [look, { cid, id: look.id }])));
  let revision = 0;
  return {
    list: cid => all.get(cid) || [],
    neutralImage: (cid, size) => previews.get(cid)?.get(size) || "",
    current: cid => selected.get(cid) || null,
    forChat(cid) {
      if (released?.worn_looks !== true || config.wardrobe !== released) return {};
      const selectedLook = selected.get(cid), item = ids.get(selectedLook);
      if (!item || item.cid !== cid || selectedLook.id !== item.id) return {};
      try {
        if (storage.getItem(KEY + cid) === item.id) return { look_id: item.id };
      } catch { /* A storage outage must not stall a text request. */ }
      return {};
    },
    get revision() { return revision; },
    image: (item, thumb = false) => root + (thumb ? item.thumbnail : item.still).path,
    preview(cid, item) {
      if (!item) return null;
      if (!all.get(cid)?.includes(item)) throw Error("wardrobe_selection");
      return {bind: () => (id, tier, abort) => loadLook(root, item, id, tier, abort)};
    },
    choose(cid, item) {
      if (!all.has(cid) || (item && !all.get(cid).includes(item))) throw Error("wardrobe_selection");
      const key = KEY + cid;
      if (item) {
        selected.set(cid, item);
        storage.setItem(key, item.id);
      } else {
        selected.delete(cid);
        storage.removeItem(key);
      }
      revision += 1;
      return (storage.getItem(key) || "") === (item?.id || "");
    },
    bind(loadDefault) {
      // Snapshot the current roster. A later selection starts a fresh stage, so
      // a delayed completion cannot install a previous look with the same ID.
      const roster = new Map(selected);
      return (characterId, tier, abort) => {
        const look = roster.get(characterId);
        return look ? loadLook(root, look, characterId, tier, abort) : loadDefault(characterId, tier, abort);
      };
    },
  };
}
