(() => {
  'use strict';

  const dialog = document.querySelector('dialog#access');
  if (!dialog || typeof dialog.showModal !== 'function') return;

  // Use the public route only on the canonical host. Local preview and native guidance stay isolated.
  const site = location.protocol === 'https:' && location.origin === 'https://snow.xiaob.dev';
  const integrated = location.protocol === 'http:' && location.port !== '' &&
    location.hostname === 'snow-preview-' + location.port + '.localhost';
  const local = integrated ||
    (location.protocol === 'http:' && ['127.0.0.1', 'localhost'].includes(location.hostname));
  const file = location.protocol === 'file:';
  const downloads = '/downloads/android/';
  const signer = '503d1b127919245b48662d0a325fb4db5f5905fb2e5fb15f905112795d4ad5ce';
  const apkType = 'application/vnd.android.package-archive';
  const limit = 768 * 1024 * 1024;
  const windowsFile = 'Xiaoji-2.1.0-win32-x64-unsigned.exe';
  const windowsPath = '/downloads/desktop/test/' + windowsFile;

  dialog.innerHTML = [
    '<section class="access-card">',
    '<button type="button" data-close aria-label="关闭" autofocus>×</button>',
    '<p class="access-label"></p><h2 id="access-title"></h2>',
    '<p class="access-status" role="status"></p>',
    '<progress aria-label="安装包下载进度" hidden></progress>',
    '<div class="access-actions"></div></section>',
  ].join('');
  const label = dialog.querySelector('.access-label');
  const title = dialog.querySelector('h2');
  const status = dialog.querySelector('.access-status');
  const progress = dialog.querySelector('progress');
  const actions = dialog.querySelector('.access-actions');
  const close = dialog.querySelector('[data-close]');
  dialog.setAttribute('aria-describedby', 'access-status');
  status.id = 'access-status';
  let operation;
  let objectUrl;

  function reset() {
    if (operation) {
      clearTimeout(operation.timer);
      operation.controller.abort();
      operation = null;
    }
    if (objectUrl) URL.revokeObjectURL(objectUrl);
    actions.replaceChildren();
    objectUrl = null;
  }

  function message(heading, details) {
    title.textContent = heading;
    status.textContent = details;
    actions.replaceChildren();
    actions.classList.remove('devices', 'mac-builds');
    dialog.scrollTop = 0;
    progress.hidden = true;
  }

  function action(text, handler) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = text;
    button.onclick = handler;
    actions.append(button);
    return button;
  }

  function link(text, href, filename) {
    const anchor = document.createElement('a');
    anchor.href = href;
    anchor.textContent = text;
    if (filename) anchor.download = filename;
    actions.append(anchor);
  }

  function sameOrigin(signal) {
    return {
      credentials: 'same-origin', mode: 'same-origin', cache: 'no-store',
      redirect: 'error', referrerPolicy: 'no-referrer', signal,
    };
  }

  // OfficialPage.kt owns both native buttons. Its exact virtual document
  // selects guidance only and never grants web, update or bridge access.
  function inOfficialViewer() {
    const entry = 'https://appassets.androidplatform.net/official/';
    return window === window.top && location.href === entry + location.hash &&
      ['', '#home', '#play', '#gallery', '#guide', '#trailer'].includes(location.hash);
  }

  async function integratedPreview(signal) {
    const response = await fetch('/', { ...sameOrigin(signal), method: 'HEAD' });
    return !signal.aborted && response.status === 200 && response.redirected === false &&
      response.headers.get('X-Snow-Preview') === 'integrated-v1';
  }

  async function checkLocalPlay(task) {
    message('本地官网预览', '正在确认本机是否已接入游玩服务…');
    const signal = task.controller.signal;
    task.timer = setTimeout(() => task.controller.abort(), 2500);
    try {
      const ready = await integratedPreview(signal);
      if (operation !== task || !dialog.open) return;
      if (ready) {
        message('本地整合预览', '已接模拟线路，不用填真实 API Key。继续后在当前窗口体验，关闭本机预览后会清除临时体验记录。');
        link('进入网页端', '/');
        return;
      }
    } catch {
      // A missing or unreachable integration never implies a playable service.
    }
    if (operation === task) message('本地官网预览', '本机未接入可用的游玩服务。这里可以浏览官网。');
  }

  function web() {
    if (inOfficialViewer()) {
      // The app normally intercepts trusted taps before this handler.
      message('返回终端', '请点顶部的「返回终端」，继续游玩。');
    } else if (local) {
      run(checkLocalPlay);
    } else if (!site) {
      message(file ? '离线文件预览' : '当前地址无法游玩',
        '请使用浏览器打开小吉终端官网，再选择「网页在线游玩」。');
    } else if (!navigator.onLine) {
      message('当前处于离线状态', '请恢复网络后，再进入网页端。');
      action('重新检查', web);
    } else {
      if (dialog.open) dialog.close();
      location.assign('/');
      return true;
    }
  }

  // The native viewer owns updates. Opening the browser picker is offline.
  function platforms() {
    reset();
    label.textContent = '小吉终端  /  2.1.0';
    message('下载与安装', '选择你正在使用的设备。');
    actions.classList.add('devices');
    const option = (name, hint, icon, activate) => {
      const button = action('', activate);
      const mark = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      mark.setAttribute('class', 'icon');
      mark.setAttribute('aria-hidden', 'true');
      const use = document.createElementNS(mark.namespaceURI, 'use');
      use.setAttribute('href', '#' + icon);
      mark.append(use);
      const text = document.createElement('span'), detail = document.createElement('small');
      text.textContent = name;
      detail.textContent = hint;
      text.append(detail);
      button.append(mark, text);
    };
    option('Android', '检查版本，下载 APK 安装包', 'android', () => open(true));
    option('iPhone 与 iPad', '用 Safari 添加到主屏幕', 'install', () => {
      label.textContent = 'iPhone 与 iPad  /  Safari';
      message('添加到主屏幕', '用 Safari 进入网页端，等终端首页打开后，点「分享」→「添加到主屏幕」。若出现「作为网页 App 打开」，请保持开启，再点「添加」。聊天需要联网。');
      action('进入网页端', web);
      back();
    });
    option('Windows', '下载 64 位安装包', 'screen', () => run(windowsEntry));
    option('macOS', '下载 Apple 芯片版或 Intel 版', 'screen', () => run(macEntry));
    if (!dialog.open) dialog.showModal();
    else actions.firstElementChild.focus();
  }

  function back() {
    action('选择其他设备', platforms).className = 'other-device';
    actions.firstElementChild.focus();
  }

  function desktopPending(platform) {
    label.textContent = platform + '  /  小吉终端';
    message(platform + ' 版正在准备中', '暂时没有可下载的安装包。现在可以先从浏览器进入终端。');
    action('进入网页端', web);
    back();
  }

  // The gateway checks one pinned file. An integrated preview also requires its own marker.
  // Do not accept a URL from metadata or contact the desktop update channel.
  async function windowsEntry(task) {
    if ((!site && !integrated) || !navigator.onLine || window !== window.top || /;\s*wv\b/i.test(navigator.userAgent)) {
      desktopPending('Windows');
      return;
    }
    label.textContent = 'Windows  /  64 位';
    message('Windows 版', '正在读取版本信息…');
    back();
    const signal = task.controller.signal;
    task.timer = setTimeout(() => task.controller.abort(), 5000);
    let bytes;
    try {
      if (integrated && !(await integratedPreview(signal))) {
        if (operation === task && dialog.open) desktopPending('Windows');
        return;
      }
      if (operation !== task || !dialog.open || signal.aborted) return;
      const response = await fetch(windowsPath, { ...sameOrigin(signal), method: 'HEAD' });
      const h = response.headers;
      const marker = /^2\.1\.0 win32-x64 unsigned ([1-9][0-9]{0,9}) ([0-9a-f]{64})$/.exec(h.get('X-Snow-Windows-Test'));
      if (response.status === 200 && response.redirected === false && marker &&
          h.get('Content-Type') === 'application/vnd.microsoft.portable-executable' &&
          h.get('Content-Disposition') === 'attachment; filename=' + windowsFile &&
          h.get('Content-Length') === marker[1] && Number(marker[1]) <= 1536 * 1024 ** 2 &&
          !h.has('Content-Encoding') && !h.has('Content-Range') && !/^0+$/.test(marker[2])) {
        bytes = Number(marker[1]);
      }
    } catch {
      // Network errors, missing files and redirects leave the web entry available.
    }
    if (operation !== task || !dialog.open) return;
    if (!bytes || signal.aborted) {
      desktopPending('Windows');
      return;
    }
    label.textContent = '小吉终端  /  2.1.0';
    message('Windows 版', '适用于 64 位系统，安装包约 ' + Math.ceil(bytes / 1000000) + ' MB。');
    link('下载安装包（EXE）', windowsPath, windowsFile);
    action('进入网页端', web);
    back();
  }

  // Two manual downloads, never an updater. The signed projection binds the full file
  // digests; the browser checks availability without transferring either large image.
  const macBuilds = [
    { chip: 'Apple 芯片版', file: 'Xiaoji-2.1.0-darwin-arm64.dmg', bytes: 426472962 },
    { chip: 'Intel 版', file: 'Xiaoji-2.1.0-darwin-x64.dmg', bytes: 432057960 },
  ];
  const macPath = build => '/downloads/desktop/' + build.file;

  async function macReady(build, signal) {
    try {
      const response = await fetch(macPath(build), { ...sameOrigin(signal), method: 'HEAD' });
      const h = response.headers;
      return response.status === 200 && response.redirected === false &&
        h.get('Content-Type') === 'application/x-apple-diskimage' &&
        h.get('Content-Disposition') === 'attachment; filename=' + build.file &&
        h.get('Content-Length') === String(build.bytes) &&
        !h.has('Content-Encoding') && !h.has('Content-Range');
    } catch {
      return false;
    }
  }

  function macOptions(available) {
    label.textContent = '小吉终端  /  2.1.0';
    const detail = available.length
      ? '从苹果菜单打开「关于本机」，按芯片或处理器选择版本。打开 DMG 后，将小吉终端拖入「应用程序」。'
      : '暂时没有可下载的安装包。可以先用 Safari 进入网页端。';
    message('macOS 版', detail);
    actions.classList.add('mac-builds');
    for (const build of available) {
      link(build.chip + ' · ' + Math.ceil(build.bytes / 1000000) + ' MB', macPath(build), build.file);
    }
    if (available.length === 1) {
      status.textContent += macBuilds.find(build => !available.includes(build)).chip + '暂不可用。';
    }
    action('进入网页端', web);
    back();
  }

  async function macEntry(task) {
    if ((!site && !integrated) || !navigator.onLine || window !== window.top || /;\s*wv\b/i.test(navigator.userAgent)) {
      macOptions([]);
      return;
    }
    message('macOS 版', '正在读取版本信息…');
    back();
    const signal = task.controller.signal;
    task.timer = setTimeout(() => task.controller.abort(), 5000);
    let ready = [];
    try {
      if ((!integrated || await integratedPreview(signal)) && operation === task && dialog.open && !signal.aborted) {
        ready = await Promise.all(macBuilds.map(build => macReady(build, signal)));
      }
    } catch {
      // A standalone preview cannot offer a player download.
    }
    if (operation !== task || !dialog.open) return;
    macOptions(macBuilds.filter((_, i) => ready[i]));
  }

  function open(android) {
    reset();
    label.textContent = (android ? 'Android' : '网页端') + '  /  ' +
      (file ? '离线文件' : local ? '本地预览' : '小吉终端');
    if (android) androidEntry();
    else if (web()) return;
    if (!dialog.open) dialog.showModal();
  }

  function androidEntry() {
    if (inOfficialViewer()) {
      message('在应用内检查更新', '请点顶部的「检查应用更新」。要继续游玩，请点「返回终端」。');
    } else if (typeof window.SnowNative?.postMessage === 'function') {
      message('在应用内检查更新', '请返回小吉终端，打开「我的 → 手机通知与来信」。旧版入口在「我的 → 手机通知与应用更新」。');
    } else if (/;\s*wv\b/i.test(navigator.userAgent)) {
      message('请使用系统浏览器', '请在系统浏览器中打开官网。已安装小吉终端也可到「我的 → 手机通知与来信」检查更新。旧版入口在「我的 → 手机通知与应用更新」。');
    } else if (file) {
      message('离线文件预览', '直接打开的文件仅供浏览。请在本机启动预览后查看安装包。');
    } else if (!site && !local) {
      message('当前地址无法下载', '请从小吉终端官网查看 Android 版。');
    } else if (site && !navigator.onLine) {
      message('当前处于离线状态', '请恢复网络后，再检查 Android 安装包。');
      action('重新检查', androidEntry);
    } else {
      run(loadFeed);
    }
  }

  function startTimeout(task) {
    clearTimeout(task.timer);
    task.timer = setTimeout(() => task.controller.abort(), 30000);
  }

  class Failure extends Error {}

  async function run(work) {
    reset();
    const task = { controller: new AbortController() };
    operation = task;
    try {
      await work(task);
    } catch (error) {
      if (operation !== task || !dialog.open) return;
      const reason = task.controller.signal.aborted ? 'timeout' :
        error instanceof Failure ? error.message : error.name === 'AbortError' ? 'cancel' : 'connection';
      reset();
      if (reason === 'exclusive') {
        message('暂时无法下载', local ? '本次预览未获授权或已过期，请重新启动预览。' :
          '下载服务暂时不可用，请稍后重试。');
      } else if (reason === 'missing') {
        message(local ? '本地未载入安装包' : '安装包暂未发布',
          local ? '请用已审核的签名包目录重新启动预览。' : '当前没有可下载的 Android 版本。');
      } else {
        if (reason === 'invalid') message('校验未通过', '无法确认安装包的完整性，已停止下载。');
        else if (reason === 'cancel') message('已取消下载', '如需继续，请重新检查安装包。');
        else if (reason === 'timeout') message('等待响应超时', '请检查连接后重试。');
        else message('暂时无法获取安装包', '请检查网络连接和可用存储空间后重试。');
        action('重新检查', androidEntry);
      }
    } finally {
      clearTimeout(task.timer);
    }
  }

  function cancel() {
    reset();
    message('已取消下载', '如需继续，请重新检查安装包。');
    action('重新检查', androidEntry).focus();
  }

  async function readJson(response) {
    if (Number(response.headers.get('content-length')) > 16384 || !response.body) throw new Failure('invalid');
    const reader = response.body.getReader();
    const buffer = new Uint8Array(16384);
    let length = 0;
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      if (length + value.length > buffer.length) throw new Failure('invalid');
      buffer.set(value, length);
      length += value.length;
    }
    try {
      return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(buffer.subarray(0, length)));
    } catch {
      throw new Failure('invalid');
    }
  }

  async function request(name, task) {
    startTimeout(task);
    const response = await fetch(downloads + name, sameOrigin(task.controller.signal));
    if (response.redirected) throw new Failure('invalid');
    if ([401, 403].includes(response.status)) throw new Failure('exclusive');
    if ([404, 410].includes(response.status)) throw new Failure('missing');
    if (response.status === 503 && (await readJson(response))?.code === 'site_waiting') {
      throw new Failure('exclusive');
    }
    if (response.status !== 200) throw new Failure('connection');
    return response;
  }

  function valid(data) {
    const version = data?.version === '2.1.0' ? data.code === 13 :
      data?.version === '2.0.0' && data.code <= 12;
    return version && data.package === 'com.projectsnow.mobile' &&
      data.debuggable === false && data.signer_sha256 === signer &&
      Number.isSafeInteger(data.code) && data.code >= 1 && data.code <= 2100000000 &&
      Number.isSafeInteger(data.apk_bytes) && data.apk_bytes > 0 && data.apk_bytes <= limit &&
      typeof data.sha256 === 'string' && /^[0-9a-f]{64}$/.test(data.sha256);
  }

  async function loadFeed(task) {
    message('检查安装包', '正在读取最新版本信息…');
    const response = await request('current.json', task);
    if (!/^application\/json(?:;|$)/i.test(response.headers.get('content-type'))) throw new Failure('invalid');
    const feed = await readJson(response);
    if (operation !== task || !dialog.open) return;
    if (!valid(feed)) throw new Failure('invalid');
    const size = (feed.apk_bytes / 1048576).toFixed(1);
    message('Android ' + feed.version,
      (local ? '本地候选，仅供预览。' : '') +
      '安装包约 ' + size + ' MiB。保存前会核对大小和 SHA-256。');
    action('下载安装包', () => run(next => download(next, feed)));
  }

  async function download(task, feed) {
    const name = 'Xiaoji-' + feed.version + '.apk';
    const resource = 'Xiaoji-' + feed.version + '-' + feed.code + '.apk';
    const signal = task.controller.signal;
    message('下载并校验', '正在准备安装包…');
    action('取消下载', cancel).focus();
    let handle;
    if (typeof window.showSaveFilePicker === 'function') {
      try {
        handle = await window.showSaveFilePicker({ suggestedName: name });
      } catch (error) {
        if (error.name === 'AbortError' || error.name === 'NotAllowedError') throw new Failure('cancel');
        // Some browsers expose the picker but block APK writes. Use a verified Blob.
      }
    }
    if (signal.aborted) return;
    const response = await request(resource, task);
    const length = response.headers.get('content-length');
    const type = response.headers.get('content-type')?.split(';')[0].toLowerCase();
    if (!response.body || (length !== null && Number(length) !== feed.apk_bytes) ||
        ![apkType, 'application/octet-stream'].includes(type)) throw new Failure('invalid');
    if (signal.aborted || !dialog.open) throw new Failure('cancel');
    progress.max = feed.apk_bytes;
    progress.value = 0;
    progress.hidden = false;
    status.textContent = '正在接收并校验安装包，请保持窗口开启。';
    const digest = new Sha256();
    let bytes = 0;
    let lastPaint = 0;
    let mismatch = false;
    const verify = new TransformStream({
      async transform(chunk, controller) {
        bytes += chunk.byteLength;
        if (bytes > feed.apk_bytes) {
          mismatch = true;
          throw new Failure('invalid');
        }
        digest.update(chunk);
        if (performance.now() - lastPaint > 90) {
          if (operation !== task) throw new Failure('cancel');
          progress.value = bytes;
          lastPaint = performance.now();
          startTimeout(task);
          await new Promise(resolve => setTimeout(resolve, 0));
        }
        controller.enqueue(chunk);
      },
      flush() {
        if (bytes !== feed.apk_bytes || digest.hex() !== feed.sha256) {
          mismatch = true;
          throw new Failure('invalid');
        }
      },
    });
    // flush must succeed before pipeTo closes (commits) the file. Mobile
    // browsers without a picker can spool the stream to their own Blob store.
    const stream = response.body.pipeThrough(verify, { signal });
    let blob;
    try {
      if (handle) {
        const target = await handle.createWritable();
        await stream.pipeTo(target, { signal });
      } else {
        blob = await new Response(stream, { headers: { 'Content-Type': apkType } }).blob();
      }
    } catch (error) {
      if (mismatch) throw new Failure('invalid');
      throw error;
    }
    if (signal.aborted || operation !== task || !dialog.open) throw new Failure('cancel');
    if (blob) {
      objectUrl = URL.createObjectURL(blob);
      message('校验通过', '请保存安装包。关闭窗口后，本次保存链接会失效。');
      link('保存安装包', objectUrl, name);
    } else {
      message('安装包已保存', '文件大小和 SHA-256 均与版本清单一致。');
    }
  }

  close.onclick = () => { reset(); dialog.close(); };
  dialog.addEventListener('cancel', reset);
  dialog.addEventListener('close', () => { if (!dialog.open) reset(); });
  dialog.addEventListener('click', event => {
    if (event.target === dialog) close.click();
  });
  window.addEventListener('pagehide', () => { reset(); dialog.close(); });
  document.querySelectorAll('button[data-web], button[data-android]').forEach(button => {
    const picker = button.hasAttribute('data-platforms') && (site || local) &&
      typeof window.SnowNative?.postMessage !== 'function';
    button.addEventListener('click', () => picker ? platforms() : open(button.hasAttribute('data-android')));
    if (!site || button.hasAttribute('data-android')) button.setAttribute('aria-haspopup', 'dialog');
    if (inOfficialViewer()) {
      if (button.hasAttribute('data-platforms')) {
        button.querySelector('use')?.setAttribute('href', '#android');
        button.querySelector('span').firstChild.nodeValue = 'Android 版';
      }
      button.querySelector('small')?.replaceChildren(button.hasAttribute('data-web') ? '返回终端' : '在应用内更新');
    }
    button.disabled = false;
  });

  // Incremental SHA-256 keeps only a 64-byte partial block and the schedule
  // in JS. SubtleCrypto.digest would require materializing the entire APK.
  const K = new Uint32Array([
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
  ]);

  function rotate(x, n) {
    return (x >>> n) | (x << (32 - n));
  }

  class Sha256 {
    constructor() {
      this.state = new Uint32Array([0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
        0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19]);
      this.words = new Uint32Array(64);
      this.tail = new Uint8Array(64);
      this.length = 0;
    }

    block(data, offset) {
      const w = this.words;
      for (let i = 0; i < 16; i++, offset += 4) {
        w[i] = (data[offset] << 24) | (data[offset + 1] << 16) | (data[offset + 2] << 8) | data[offset + 3];
      }
      for (let i = 16; i < 64; i++) {
        const x = w[i - 15], y = w[i - 2];
        w[i] = w[i - 16] + (rotate(x, 7) ^ rotate(x, 18) ^ (x >>> 3)) + w[i - 7] +
          (rotate(y, 17) ^ rotate(y, 19) ^ (y >>> 10));
      }
      const s = this.state;
      let a = s[0], b = s[1], c = s[2], d = s[3], e = s[4], f = s[5], g = s[6], h = s[7];
      for (let i = 0; i < 64; i++) {
        const t1 = h + (rotate(e, 6) ^ rotate(e, 11) ^ rotate(e, 25)) +
          ((e & f) ^ (~e & g)) + K[i] + w[i];
        const t2 = (rotate(a, 2) ^ rotate(a, 13) ^ rotate(a, 22)) + ((a & b) ^ (a & c) ^ (b & c));
        h = g; g = f; f = e; e = (d + t1) | 0;
        d = c; c = b; b = a; a = (t1 + t2) | 0;
      }
      s[0] += a; s[1] += b; s[2] += c; s[3] += d;
      s[4] += e; s[5] += f; s[6] += g; s[7] += h;
    }

    update(data) {
      const used = this.length % 64;
      this.length += data.length;
      let offset = 0;
      if (used) {
        offset = Math.min(64 - used, data.length);
        this.tail.set(data.subarray(0, offset), used);
        if (used + offset < 64) return;
        this.block(this.tail, 0);
      }
      for (; offset + 64 <= data.length; offset += 64) this.block(data, offset);
      this.tail.set(data.subarray(offset));
    }

    hex() {
      const used = this.length % 64;
      const padding = new Uint8Array((used < 56 ? 64 : 128) - used);
      padding[0] = 0x80;
      const view = new DataView(padding.buffer);
      view.setUint32(padding.length - 8, Math.floor(this.length / 0x20000000));
      view.setUint32(padding.length - 4, this.length * 8);
      this.update(padding);
      return Array.from(this.state, word => word.toString(16).padStart(8, '0')).join('');
    }
  }
})();
