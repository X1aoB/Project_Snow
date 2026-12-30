"use strict";

const { TRUST, target, select, save } = require("./updates.cjs");
const { HOME } = require("./policy.cjs");
const { version } = require("../package.json");

const manual = HOME + "official/";
const caution = "请先导出并核对备份，退出应用后再用同平台、同架构的可信安装包。保留上一版安装包，不要卸载或清空数据。";

function updateMenu(win, { dialog, shell, session }) {
  let busy = false;
  const show = options => dialog.showMessageBox(win, options);
  const explain = async message => {
    if (win.isDestroyed()) return;
    const { response } = await show({
      message, detail: `当前版本 ${version} · ${process.platform} ${process.arch}\n\n${caution}\n\n手动下载请在系统浏览器查看官网。\n${manual}`,
      buttons: ["保留本版", "打开官网"], cancelId:0, defaultId:0,
    });
    if (response === 1) await shell.openExternal(manual);
  };
  async function check(rollback) {
    if (busy || win.isDestroyed()) return;
    busy = true;
    try {
      const identity = target(process.platform, process.arch);
      if (!TRUST.key || !(process.platform === "win32" ? TRUST.windowsSignerSha256 : TRUST.macTeam)) {
        await explain("此内测版未配置发行签名，不能在应用内下载更新或回退包");
        return;
      }
      const network = session.fromPartition("desktop-updates", { cache:false });
      const fetch = (url, options) => network.fetch(url, options);
      const selected = await select(fetch, identity, TRUST.key, version, rollback);
      if (!selected) {
        await explain(rollback ? "没有适用于本版的已核验回退包" : "没有更高的已核验版本");
        return;
      }
      if (win.isDestroyed()) return;
      const { response } = await show({
        message: (rollback ? "手动回退至 " : "发现新版 ") + selected.version,
        detail: `当前版本 ${version} · ${process.platform} ${process.arch}\n${selected.notes}\n\n${selected.url}\n${Math.ceil(selected.bytes / 1024 / 1024)} MiB\n\n${caution}`,
        buttons: ["稍后再说", "选择目录并下载"], cancelId:0, defaultId:0,
      });
      if (response !== 1 || win.isDestroyed()) return;
      const destination = await dialog.showOpenDialog(win, {
        title:"选择保存安装包的目录", properties:["openDirectory", "createDirectory"],
      });
      if (destination.canceled || destination.filePaths.length !== 1) return;
      await save(fetch, selected, destination.filePaths[0], undefined, ratio => {
        if (!win.isDestroyed()) win.setProgressBar(ratio);
      });
      if (!win.isDestroyed()) await show({
        message:"安装包摘要与系统签名已核验", detail: selected.file + "\n\n" + caution + "安装需由你手动确认。",
      });
    } catch {
      await explain("检查或下载未完成。请检查网络、磁盘空间和签名，或选择没有同名文件的目录。").catch(() => {});
    } finally {
      if (!win.isDestroyed()) win.setProgressBar(-1);
      busy = false;
    }
  }
  return [
    { label:"检查应用更新", click: () => check(false) },
    { label:"下载上一版", click: () => check(true) },
  ];
}

module.exports = { updateMenu };
