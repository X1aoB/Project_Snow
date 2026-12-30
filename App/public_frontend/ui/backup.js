// 一键导出和导入：单聊、群聊、收藏、手账和偏好，不含 API Key。1.x 的两种备份文件也能读。
import { h, icon, ask, sheet, toast, loadStyles } from "/ui/dom.js";
import { fileStamp, saveFile } from "/ui/parts.js";
import { portableCopy, validateHistoryBackup } from "/modules/runtime.js";
import { mergeDialogueReceipts } from "/dialogue-context.js";
import { ENVELOPE_BYTES, MAX_BYTES, isSealed, openBackup, sealBackup } from "/ui/backup-crypto.js";

const PREFIX = "dialogue_context_v1:";
const PROBLEMS = { group_backup_pending: "还有一轮群聊没有确认结果，先去那个群看一眼。", history_busy: "等她们说完，或者回到正在使用的标签页再来。", backup_too_large: "文件太大了，读不了。", group_backup_too_large: "群聊部分太大了，读不了。",
  backup_locked: "密码不对，或文件已经损坏。请核对后再试。",
  backup_password_short: "请设置至少 10 个字符的备份密码。",
  backup_version: "这份加密备份用了更新的格式，请先更新小吉终端。",
  crypto_unavailable: "这个浏览器暂时不能加密或解密，请用支持安全连接的浏览器打开。",
  group_store_unavailable: "群聊暂时不可用。等群聊恢复后，再导入整份备份。",
  notebook_unavailable: "这份手账中有无法识别的角色，请保留原文件。",
  history_storage_required: "浏览器没有存下来，请检查剩余空间。" };
const problem = error => PROBLEMS[error?.message] || "这不是小吉终端的备份文件，或者文件坏了。没有导入任何内容。";

// Return the result, never the password. Closing the sheet also cancels an in-flight operation.
async function withPassword(creating, operation, checkOnly = false) {
  if (!globalThis.crypto?.subtle) throw Error("crypto_unavailable");
  await loadStyles("/ui/forms.css");
  return new Promise(resolve => {
    const field = label => h("input", { type: "password", autocomplete: creating ? "new-password" : "off",
      "aria-label": label, placeholder: label, spellcheck: false });
    const first = field("备份密码"), again = field("再输一次备份密码");
    const error = h("p.error", { role: "alert" }), action = creating ? "加密并导出" : "解锁备份";
    const submit = h("button.btn.primary", { type: "submit" }, action);
    submit.setAttribute("form", "backup-password");
    const form = h("form.stack", { id: "backup-password", autocomplete: "off" },
      h("label.field", {}, icon("key"), first), creating && h("label.field", {}, icon("key"), again), error);
    first.autofocus = true;
    let result = null;
    const box = sheet({ title: creating ? "设置备份密码" : "打开加密备份",
      note: creating ? "至少 10 个字符，请单独保存。忘记密码就无法打开这份文件。加密只保护导出的文件。"
        : checkOnly ? "输入导出时设置的密码。只在本机核对，不会导入或上传记录。"
        : "输入导出时设置的密码。解锁后可以先查看记录数量，再决定是否导入。",
      body: [form], foot: [h("button.btn", { onclick: () => box.close() }, "取消"), submit],
      onclose: () => { first.value = again.value = ""; resolve(result); } });
    form.onsubmit = async event => {
      event.preventDefault();
      if (submit.disabled) return;
      if (creating && first.value !== again.value) {
        error.textContent = "两次输入的密码不一样。";
        return again.focus();
      }
      error.textContent = "";
      first.disabled = again.disabled = submit.disabled = true;
      submit.textContent = creating ? "加密中…" : "解锁中…";
      try {
        const value = await operation(first.value);
        if (!box.dialog.open) return;
        result = value;
        box.close();
      } catch (cause) {
        if (!box.dialog.open) return;
        error.textContent = PROBLEMS[cause?.message] || "没有完成，请稍后再试。";
        first.disabled = again.disabled = submit.disabled = false;
        submit.textContent = action;
        first.select();
      }
    };
  });
}

export async function exportAll(host, encrypted = false) {
  try {
    const backup = await host.exportHistory(), states = await host.storeAll("app_state"), store = host.groups()?.client.store;
    const notebooks = states.filter(state => state.key.startsWith(PREFIX) && state.memories?.length).map(({ characterId, memories }) => ({ characterId, memories })), groups = store ? await store.exportBackup() : null;
    const json = JSON.stringify({ ...validateHistoryBackup(backup), notebooks: portableCopy(notebooks), ...(groups?.groups.length ? { groups } : {}) });
    // A failed group boot leaves single chat usable. The in-memory fallback can
    // likewise be useful, but neither case warrants replacing a full backup.
    const missing = [!host.groupHistoryAvailable() && "群聊记录暂时读不出来", !host.state.storageAvailable && "浏览器暂时读不到完整的本机记录"].filter(Boolean);
    if (missing.length && !await ask({ title: "只导出能读取的记录？",
      note: `${missing.join("。")}。请保留原有备份，恢复后再导出完整记录。`, action: "导出部分记录" })) return;
    const plain = new TextEncoder().encode(json);
    let file;
    try {
      if (plain.length > MAX_BYTES) throw Error("backup_too_large");
      file = encrypted ? await withPassword(true, password => sealBackup(plain, password)) : new Blob([plain], { type: "application/json" });
    } finally { plain.fill(0); }
    if (!file) return;
    const result = await saveFile(file, `小吉终端-${missing.length ? "部分记录" : "记录"}-${fileStamp()}.${encrypted ? "snow" : "json"}`);
    if (!result) return;
    const status = result === "saved" ? "已保存备份。" : "已请求下载，请确认文件已保存。";
    toast(status + (missing.length ? "仅含部分记录。" : "") +
      (encrypted ? "请单独保管密码。" : "文件含明文聊天，请自己收好。"));
  } catch (error) { toast(PROBLEMS[error?.message] || "没有导出成功，请再试一次。"); }
}

async function readBackup(host, text) {
  const value = JSON.parse(text), onlyGroups = value?.format === "project-snow-group-backup", groups = onlyGroups ? value : value?.groups, single = onlyGroups ? null : validateHistoryBackup({ ...value, groups: undefined, notebooks: undefined });
  const notebooks = portableCopy(value?.notebooks ?? []), seen = new Set();
  if (!Array.isArray(notebooks)) throw Error("backup_invalid");
  for (const item of notebooks) {
    if (!item || typeof item.characterId !== "string" || seen.has(item.characterId) || !Array.isArray(item.memories)
      || item.memories.some(entry => !entry?.memory?.memory_id || typeof entry.proof !== "string")) throw Error("backup_invalid");
    if (!host.characterById(item.characterId)) throw Error("notebook_unavailable");
    seen.add(item.characterId);
  }
  const { parseGroupBackup } = groups ? await import("/modules/group-backup.mjs") : {}, parsed = groups ? parseGroupBackup(groups) : null;
  const ui = single?.appState.find(item => item.key === "ui_preferences");
  const favourites = [ui?.favoriteLines, ui?.favoriteStickerIds].reduce((total, list) => total + (Array.isArray(list) ? list.length : 0), 0);
  const counts = { people: single ? new Set(single.messages.map(message => message.characterId)).size : 0,
    messages: (single?.messages.length || 0) + (parsed?.counts.messages || 0), groups: parsed?.counts.groups || 0,
    notebooks: notebooks.length, favourites };
  return { single, notebooks, parsed, counts };
}

function describe({ people, messages, groups, notebooks, favourites }) {
  return [people && `${people} 位角色`, groups && `${groups} 个群`, notebooks && `${notebooks} 本手账`,
    favourites && `${favourites} 项收藏`, `${messages.toLocaleString("zh-CN")} 条消息`].filter(Boolean).join("、");
}

function compareIds(label, ids, messages) {
  const saved = new Set(messages?.map(message => message.id));
  const missing = ids.reduce((n, id) => saved.has(id) ? n : n + 1, 0);
  const count = number => number.toLocaleString("zh-CN");
  const result = !ids.length ? "本机没有消息可对照。" : missing
    ? `本机 ${count(ids.length)} 条消息中，有 ${count(missing)} 条的编号不在文件里。`
    : `本机 ${count(ids.length)} 条消息的编号都在文件里。`;
  return h("p", {}, h("b", {}, label), "　", result);
}

// This path has no import action, even if the visitor presses Enter twice while unlocking.
async function checkBackup(host, { single, parsed, counts }, sealed) {
  let ids;
  try { ids = await host.backupMessageIds(); } catch { /* Never treat a failed read as an empty device. */ }
  const box = sheet({ title: "备份可以打开", note: `${sealed ? "加密文件" : "明文 JSON"}里有 ${describe(counts)}。`,
    body: [
      ...(ids ? [compareIds("单聊", ids.single, single?.messages), compareIds("群聊", ids.group, parsed?.backup.messages)]
        : [h("p.error", {}, "只核对了文件。本机记录暂时无法完整读取，或正在使用中。请保留备份，稍后在正在使用的标签页重试。")]),
      h("p.note", {}, "仅在本机核对，没有导入或上传。消息编号相同不代表内容一致，也不能说明手账和收藏是否齐全。"),
    ], foot: [h("button.btn.primary", { onclick: () => box.close() }, "知道了")] });
}

/** Only fills in what is missing: nothing on this device is replaced. */
export async function importAll(host, text) {
  const session = host.state.account?.session_id;
  const checkOwner = () => {
    if (session !== host.state.account?.session_id || host.state.changingAccount) throw Error("record_session_changed");
  };
  const { single, notebooks, parsed, counts } = await readBackup(host, text), store = host.groups()?.client.store;
  const requireGroups = () => {
    checkOwner();
    if (counts.groups && (!store || !host.groupHistoryAvailable() || store !== host.groups()?.client.store))
      throw Error("group_store_unavailable");
  };
  requireGroups();
  return { counts,
    async run() {
      requireGroups();
      if (single) await host.importHistory(single);
      if (notebooks.length) {
        checkOwner();
        const rows = [];
        for (const { characterId, memories } of notebooks) {
          const key = PREFIX + characterId, old = await host.storeGet("app_state", key);
          rows.push({ sessionContextPackage: "", ...old, key, characterId, memories: mergeDialogueReceipts(memories, old?.memories || []) });
        }
        checkOwner();
        await host.writeHistoryRows({ appState: rows });
        await host.reloadHistory();
      }
      if (counts.groups) {
        // Loading the single-chat history can re-open or retire the group database.
        requireGroups();
        await store.restoreBackup(parsed.backup);
        await host.groups().refresh();
      }
    } };
}
const syncing = host => host.state.account?.records?.enabled && !host.state.cloud?.paused;
export function chooseBackup(host, { checkOnly = false } = {}) {
  const openedFor = host.state.account?.session_id;
  const input = h("input", { type: "file", accept: ".json,.snow,application/json", onchange: async () => {
    const file = input.files?.[0];
    if (!file) return;
    if (file.size > MAX_BYTES + ENVELOPE_BYTES) return toast(PROBLEMS.backup_too_large);
    let plan;
    try {
      const bytes = new Uint8Array(await file.arrayBuffer()), sealed = isSealed(bytes);
      if (!sealed && /\.snow$/i.test(file.name)) throw Error("backup_invalid");
      if (!sealed && bytes.length > MAX_BYTES) throw Error("backup_too_large");
      const text = sealed ? await withPassword(false, password => openBackup(bytes, password), checkOnly)
        : new TextDecoder("utf-8", { fatal: true }).decode(bytes);
      if (text === null) return;
      // Sign-in can expose the new account while its initial pull is still
      // updating the archive. Finish that pull before planning the merge.
      if (host.state.accountReady) {
        toast("等首次同步完成后，就可以核对这份备份。");
        await host.state.accountReady;
      }
      if (openedFor !== host.state.account?.session_id || host.state.changingAccount)
        return toast("登录状态已改变，请确认账号后重新选择文件。");
      if (checkOnly) return await checkBackup(host, await readBackup(host, text), sealed);
      plan = await importAll(host, text);
    } catch (error) { return toast(problem(error)); }
    const what = describe(plan.counts);
    const cloud = syncing(host), session = host.state.account?.session_id;
    if (!await ask({ title: "导入这份备份？", note: `里面有 ${what}。只补上没有的，不覆盖现在的记录，也不产生费用。${cloud ? "新增记录也会同步到当前账号。" : ""}`, action: "导入" })) return;
    if (session !== host.state.account?.session_id || cloud !== syncing(host)) return toast("登录或同步状态已改变，请确认账号后重新选择文件。");
    try { await plan.run(); toast("导入好了"); }
    catch (error) { toast(PROBLEMS[error?.message] || "导入没有完成，请保留备份。部分记录可能已经写入，可以重新导入。"); }
  } });
  input.click();
}

/** What is stored in this browser, and what to do with it. */
export async function openStorage(host) {
  await loadStyles("/ui/panels.css");
  const size = await host.storageBytes(), all = h("button.btn.danger", { onclick: async () => {
    const scope = await host.confirmHistoryClear("清空全部记录？", "将删除所有单聊、群聊、收藏和手账", "全部清空");
    if (!scope) return;
    try { await host.clearAllHistory({ scope }); box.close(); toast("本机记录已清空"); } catch (error) { toast(PROBLEMS[error?.message] || "没有清空成功，请再试一次。"); }
  } }, icon("trash"), "清空全部记录");
  const { bytes } = await import("/ui/parts.js");
  const counts = await host.backupMessageIds().catch(() => null);
  const box = sheet({ title: "这台设备上的记录", note: `本站在浏览器中约占 ${bytes(size)}。`,
    body: [counts ? h("dl.facts", {}, h("dt", {}, "单聊消息"), h("dd", {}, `${counts.single.length} 条`),
      h("dt", {}, "群聊消息"), h("dd", {}, `${counts.group.length} 条`)) : h("p.note", {}, "暂时无法统计完整的消息数量。"),
    h("p.note", {}, `浏览器中的记录没有加密。清空前，请先在「${host.state.config?.accounts?.enabled ? "账号与记录" : "聊天记录"}」导出备份并核对文件。`)],
    foot: [h("button.btn", { onclick: () => box.close() }, "返回"), all] });
}
