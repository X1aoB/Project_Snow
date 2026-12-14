// 断开线路时让本机保存的凭证作废。只在断开、换线路，或上次作废没完成时加载。
const PENDING_KEY = "project-snow-public:byok-revoke";

// 服务端 POST /byok/revoke 不带参数：作废这个匿名身份在此刻之前签发的全部「本机保存」凭证（v2），
// 仅当前标签页的凭证（v1）不受影响。所以作废必须在签发新的本机凭证之前完成，否则会连新凭证一起作废。
// 待作废标记存在 localStorage，所有标签页共用：网络错误、5xx、429 时保留，下次打开页面或下次签发前重试；
// 其他 4xx（例如回滚后的旧服务端没有这个接口）重试也没用，直接放弃。返回 true 已作废、null 放弃、false 待重试。
async function revoke(api, storage) {
  storage.setItem(PENDING_KEY, "1");
  try {
    await api("/byok/revoke", { method: "POST", timeoutMs: 15000, body: "{}" });
  } catch (error) {
    if (!(error?.httpStatus && error.httpStatus < 500 && error.httpStatus !== 429)) return false;
    storage.removeItem(PENDING_KEY);
    return null;
  }
  storage.removeItem(PENDING_KEY);
  return true;
}

// 断开线路和启动时重试用：返回给用户看的提示。
export async function revokeCredential(api, storage) {
  const done = await revoke(api, storage);
  return done ? "线路断开了，凭证已经作废"
    : done === null ? "线路断开了。服务器没能作废凭证，它会到期失效"
      : "线路断开了。服务器还没确认作废，下次打开会再试";
}

// 签发前调用：replacing 表示要换掉一张本机凭证（app.js 已在本地删掉它）；keep 表示这次要签发本机凭证。
// 作废没有完成时不能签发新的本机凭证；「仅当前标签页」的凭证不受之后重试影响，可以照常签发。
export async function revokeBeforeIssue(api, storage, keep, replacing) {
  if (!replacing && !storage.getItem(PENDING_KEY)) return;
  if (await revoke(api, storage) === false && keep) {
    throw new Error("上一条线路还没作废，请稍后再试，或者先选「关掉页面就忘」。");
  }
}
