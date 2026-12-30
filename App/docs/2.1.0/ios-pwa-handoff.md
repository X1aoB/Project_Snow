# 小吉终端 2.1.0 · iOS Safari 与主屏幕网页 App

> **已接续**　前端部分已经完成，做法、缺陷和测试见[界面交接](ui-handoff.md)的第二轮。源码预检 `scripts.check_pwa_candidate` 现在通过。隔离预览改用正式网页自己的清单、图标声明和两个模板，只多装一个读状态的探针。下文里「待接入」「当前预期不通过」等说法是接入前的情况，留作对照。iPhone 真机仍未验收。

2026-12-29。本单由负责人自行转交。工作树为 `.claude/worktrees/snow-2.1.0-ui`，下文路径相对 `App`。先读本单和[测试记录](ios-pwa-verification.md)。保留当前未提交的 2.1.0 增量。暂停 App Store 路线，不改原生签名、商店资料或线上服务。

## 可以直接交给 Claude 的任务

请接手小吉终端 2.1.0 的正式网页前端，完成 Safari 浏览器和主屏幕模式。Codex 已交付服务端、最小权限、安装资源、版本协议、隔离预览及验收用例。请在既有网页上完成安装入口、独立窗口、安全区与键盘、触控与滚动、播放恢复、断网反馈、更新交互和正式的两个模板。以下测试夹具只能用于对照。请独立接好正式入口并交回截图、改动清单、首屏体积、预检、实测结果和未验项。不要联系外部服务做真实调用，不部署、不提交商店、不改生产权限。真机无法执行的项目写待验，交由负责人核验。

### 先分清当前状态

| 范围 | 已交付 | 后续负责人 |
| --- | --- | --- |
| 服务端 | [资源和 HTTP 策略](../../backend/snow_app/pwa.py)、[入口挂载](../../backend/snow_app/public_main.py)，在 2.1.0 网页候选启用 | Codex 维护接口、安全与验收 |
| 隔离预览 | [启动脚本](../../scripts/preview_pwa.py)只在临时合成站点内注入声明、模拟线路和[测试代码](../../tests/fixtures/pwa)。站点仅监听 Windows 回环 | 供双方验证交互。不要复制预览探针和模拟授权 |
| 正式网页 | 已有 viewport-fit、软键盘适配、兼容层、Apple 图标和版本横幅。正式清单链接、180 图标引用、主屏幕声明、注册与提示、离线模板仍待接入 | Claude 独占前端文件和视觉实现 |
| 发布 | 本地候选，未修改线上 2.0.0、DNS、CDN、证书或商店。预览没有玩家账号和生产模型 | 由负责人核验，并单独决定是否上线 |

## 1. 正式入口和安装

1. 在 [public_frontend/index.html](../../public_frontend/index.html) 的 head 只保留一份以下各项。保留 favicon、分享图、canonical、隐私页、站点验证、主题色及允许缩放的 viewport。旧的 192 Apple 引用改为 180。已有浏览器分享图继续用原地址。

```html
<link rel="manifest" href="/manifest.webmanifest">
<link rel="apple-touch-icon" sizes="180x180" href="/pwa/icon-180.png">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="小吉终端">
```

2. 在“我的”或帮助中提供可再次打开的安装说明。Safari 使用分享菜单中的“添加到主屏幕”，如显示“作为网页 App 打开”则开启，再点添加。缺少操作时说明如何编辑操作。不要依赖 `beforeinstallprompt`，不要用伪造的系统弹窗。依据[Apple 操作指南](https://support.apple.com/zh-cn/guide/iphone/iphea86e5236/ios)。
3. 用 `navigator.standalone === true` 或 `matchMedia("(display-mode: standalone)").matches` 识别独立窗口。独立窗口隐藏重复安装引导，保留返回、回首页、退出弹层的入口。处理外部链接回跳、横竖屏、浅色与深色启动背景。[WebKit 对独立启动的说明](https://webkit.org/blog/13878/web-push-for-web-apps-on-ios-and-ipados/)。
4. 提醒玩家先确认记录保存方式。iOS 17.2 起，安装时可能复制登录 Cookie，浏览器的其他本地存储不会一同迁移。进入后重新检查会话，允许重新登录、重新配置和使用已有记录同步。不要承诺访客记录自动迁移，不通过 URL、剪贴板或 Worker 转移 Key。[WebKit 的登录与存储说明](https://webkit.org/blog/14787/webkit-features-in-safari-17-2/)。
5. 避免首屏加载安装说明、诊断工具和更新 UI 的全部逻辑。当前首屏测量为 192483 / 192594 字节，余量 111 字节。复用 [first-screen.mjs](../../public_frontend/modules/first-screen.mjs) 和首屏完成后的延迟加载点，必要时先拆出非首屏内容。保留现有预算。

## 2. 已有服务端合同

下列 GET 和 HEAD 地址由 FastAPI 提供。根路径不带账号、密钥或渠道参数。保留站内登录、公开 v1、public-state-2、IndexedDB v4 和请求快照协议。

| 地址 | 内容 | 正式接入要点 |
| --- | --- | --- |
| `/manifest.webmanifest` | `application/manifest+json`，名称“小吉终端”，`id`、`start_url`、`scope` 都是 `/`，`display=standalone` | 不另建同名静态文件，不拆出第二个应用标识 |
| `/pwa/icon-180.png`、`/pwa/icon-192.png`、`/pwa/icon-512.png` | 由已有 1024 品牌源按固定尺寸生成的 RGB PNG | 首个给 Apple，另外两个供清单使用。不要滥标 maskable |
| `/pwa/version.json` | 仅 `release` 和 `worker_ready`。前者为 64 位十六进制摘要 | `release` 覆盖包身份、图标、清单和模板。同一 2.1.0 换包也可能变化。读取失败时保留在线功能 |
| `/sw.js` | 同源 JS，`Service-Worker-Allowed: /`，独立严格 CSP | 两模板都没有时返回 404 且版本显示未就绪。残缺或非法时资源返回 503。不得改成用老 Worker 或测试脚本兜底 |

未完成前端时，生产路径没有可运行的正式 Worker。预览在测试进程内显式提供独立模板。后端从已验证的包身份构造每进程一致的快照。开发目录改动后重启本地进程再测。不要把预览路由、会话或测试开关打进候选包。

### Claude 提供的两个新文件

- `public_frontend/pwa/worker.js.in`。以[行为样例](../../tests/fixtures/pwa/worker.js.in)和[浏览器测试](../../tests/browser/test_pwa.py)为合同。保留下列三个带双引号的占位串，各出现一次。服务端替换整个字符串。模板不自行查密钥、账号、聊天记录或其他动态信息。

```js
const RELEASE = "__SNOW_RELEASE__";
const OFFLINE = "__SNOW_OFFLINE__";
const POLICY = "__SNOW_OFFLINE_CSP__";
```

- `public_frontend/pwa/offline.html.in`。参考[最小测试页](../../tests/fixtures/pwa/offline.html.in)，做正式视觉。两个文件各为 UTF-8，非空且每个不超过 64 KiB。离线文档只需静态文字、一个 `<style>` 和一个 `<a href="/">重新连接</a>`。Logo 可用一次 `<img src="__SNOW_ICON_URL__" ...>`，由服务器内联。不要有脚本、远程资源、表单、内联事件、style 属性、跳转或统计。允许的静态元素见 `_OfflineMarkup`。样式由服务端计算 CSP 哈希。Worker 构造离线响应时须带回 `POLICY`，保持 503、no-store、nosniff、noindex 和三个设备权限关闭。

### 注册、离线和更新顺序

1. 首屏可用后，再在支持且安全的普通网页中检测注册能力。排除 Android、原生 iOS、桌面内嵌容器和本地 file 等非网站入口。先确认离线资源就绪，同源注册 `/sw.js`，作用域 `/`，`updateViaCache: "none"`。有些旧浏览器无此选项或接口，失败时保持线上功能。[MDN 的更新缓存语义](https://developer.mozilla.org/en-US/docs/Web/API/ServiceWorkerRegistration/updateViaCache)。
2. Worker 只接管同源、无查询串的 `GET /` 与 `GET /index.html` 文档导航。带 Authorization、Range 的请求直通。仅网络失败返回静态离线页，已有 401、403、404、429、5xx 和维护页原样透传。不要把隐私页、接口、图片、语音、模型、流式回复、跨域请求或导出文件变成离线页。
3. 不创建 Cache Storage，不缓存 HTML、接口或模型请求，不读写玩家 IndexedDB、会话或本地记录。离线页随 Worker 安装字节提供。只允许原有带指纹的公共静态资源按已有 HTTP 策略复用。首次访问尚未安装、系统清除网站数据或彻底失网时可能只有系统断网页，不承诺离线聊天。
4. 已开的页面监听 online、offline、pageshow 和可见性变化。用现有提示区说明网络情况，保留输入和回看，不能挡住顶部返回、段落按钮或发送。恢复网络时只核对未决回执，不擅自重发模型、图片、合成、评论、发帖或后台任务。勿用高频轮询。
5. 复用 [app.js](../../public_frontend/app.js) 的 `checkBuildUpdate`、`build-update-banner`、`apply-build-update` 和保存流程。将 `release` 纳入既有版本比对及忽略键，避免同版本换包漏报。复用原有聚焦与五分钟检查，不另起一组计时器。用 `registration.update()`，等候新 Worker 进入 waiting。新旧版本用 MessageChannel 请求 `{type:"SNOW_VERSION"}`，取得 `{type:"SNOW_VERSION", release}`。
6. 安装时不强制激活。用户确认后复查合成输入、录入、播放、上传、生成、保存、会话写锁和其他标签状态。保存草稿和会话成功后，向已核对版本的 waiting Worker 发送 `{type:"SNOW_ACTIVATE", release}`。Worker 校验同源窗口、入口和目标摘要。**先监听 controllerchange，再请求切换，最后读一次版本**。不要循环给即将退出的旧 Worker 发消息。只有主动确认的页面可在核验成功后刷新一次，其他页面不强制刷新。超时保留旧页面和草稿。首次取得控制权不刷新。
7. 静态资源缺失时提示有可用更新或等待恢复，不从旧版本拼装文件。保留既有更新路径，避免降级后仍用过期资源。若回滚到无 Worker 版本，先验证同源旧注册的处理与退出策略，严禁清空全站存储。

## 3. Safari 交互与语音

| 位置 | 留意和处理 | 通过条件 |
| --- | --- | --- |
| [sky.css](../../public_frontend/sky.css)、[interaction.js](../../public_frontend/ui/interaction.js) | 复用四边安全区、visualViewport、可用高度和键盘偏移。只计算一次底部安全区，避免工具栏变化被当作键盘。处理旋转、缩放和收起后的回弹 | 320 至 430 宽、横竖屏、大小字体下无折叠边框，光标、发送、语音、上/下段按钮都可见可点 |
| 长文本、舞台和弹层 | 焦点输入字体至少 16 CSS px，避免强制禁用缩放。中文组合输入期间回车不发送。滚动限定到内容区，兼容旧 WebKit 的触控和惯性滚动。减少动画时避免强制过渡 | 单聊、面对面、群聊和小聚不丢草稿。动作描述常驻可回看，语音结束保留末段，手动翻段不被抢回，选中头像颜色正常 |
| [compatibility.mjs](../../public_frontend/modules/compatibility.mjs) | 入口已先加载兼容层。真正缺失 structuredClone 已有 Map、Set、类型化数组回退。额外复现到同名属性存在但值为 undefined 时兼容层会跳过安装。建议按可调用性判断并尊重只读属性。检查 matchMedia 的旧 addListener、被禁用的存储和缺失 Worker | 不要全局替换正常原生 API。验缺失与不可调用两种情况。旧 WebView 91 保持原支持范围 |
| 前后台与回执 | `pagehide.persisted` 保留现有写锁流程。`pageshow` 恢复时只同步一次场景、连接和回执 | 不双发、不重复扣费、不误关写入权限。无发言结果可继续聊天，无需清空历史 |
| [voice.js](../../public_frontend/ui/voice.js)、[voices.js](../../public_frontend/ui/voices.js) | 第一次用户手势内建立或恢复 AudioContext，兼容 webkitAudioContext。区分生成、解码和真实播放进度。失败提供原片段手动重播 | 切后台、锁屏、耳机或来电中断后不重买。切角色时停旧音和口型。本轮未能播放仍能看文字 |

### 复测发现的三个前端问题

1. 在 390×844 的对话中，隔离探针使用现有 `.banners` 展示断网提醒。顶部返回、发送都能点，提示仍会压住部分约定卡片。请给网络提示保留正常布局空间，避免抢占焦点或遮住原控件。前端不得引用测试探针。
2. 在 Chromium 91 的 320×568 竖屏打开基地地图。关闭活动时切到外区，`.sheet-body` 内容宽 333 px、可视宽 320 px。打开活动时去宿舍，第一名角色卡片的下缘为 620 px，超过可见底部 568 px。检查 [floor-plan.css](../../public_frontend/ui/floor-plan.css) 的 185 至 234 行，尤其是外区宽高比和最小高度、依赖 `:has(.zone-open)` 的规则。该引擎实测不支持 `:has` 和 dvh。可用组件状态类处理紧凑布局，复用已有视口变量。不要仅裁掉溢出部分。390×844、568×320、812×375、844×390 已通过，不能改坏。
3. 在空白配置首次启动前分别执行 `delete globalThis.structuredClone` 和 `Object.defineProperty(window, "structuredClone", {configurable:true,writable:true,value:undefined})`。第一种可进入，第二种未能加载角色。核对兼容层 helper 对属性存在性和可调用性的判断。两项均为合成旧 API 环境。

复现地图使用 `tests/browser/test_local_interactions.py::test_short_screens_show_the_room_and_the_first_visitor_together`。请使用 Chromium 91 与 WebKit 各复测原 6 个参数组合。截图、测量与失败保留在本机验收包内。

### 录音权限结论

本轮只验证已有语音输出。应用和网关都保留 `camera=(), microphone=(), geolocation=()`，无录音自动授权、录音上传、通知订阅、定位或后台录制。用户选城由站内接口处理，未选城市按季节模拟。键盘自带听写属于系统操作，不需要网页请求麦克风。

将来单独批准语音录入时，先确认浏览器与独立窗口均在可信 HTTPS 上可用。仅录音入口按用户手势请求 `getUserMedia({audio:true,video:false})`。同时核对网关与应用响应策略，只对确需的同源入口开放麦克风。拒绝、硬件占用、切后台、结束、取消和切换会话都要停止所有轨道，临时音频及时销毁。明确识别服务、费用、保留期与撤回方式，再讨论是否上传。[MDN 录音能力](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia)和[麦克风响应策略](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Permissions-Policy/microphone)。

## 4. 交回验收

在 App 目录用现有隔离测试环境执行。不要读取玩家运行目录、真实 Key 或访问生产。

```powershell
python -B -m scripts.check_pwa_candidate
python -B scripts/measure_first_screen.py
python -B -m pytest -q tests/test_pwa.py tests/test_pwa_gateway.py
python -B -m pytest -q tests/browser/test_pwa.py tests/browser/test_phone_viewport.py tests/browser/test_audio_unavailable.py
python -B -m scripts.preview_pwa
```

有真实候选包后再执行 `python -B -m scripts.check_pwa_candidate --bundle .build/public-ui`，核验 Git 产出的包身份。正式源码预检当前预期不通过。预检只能确认文件和声明，不能证明用户能安装。网关测试需提供匹配版本 Caddy。测试站注入了独立探针，不能用它替代正式候选复测。

交回时标明实际测过的环境。用不注入 `/__pwa__/` 的真实候选在隔离 HTTPS 来源跑首次访问、注册、安装、断网及两版本升级，按[真机表](ios-pwa-verification.md)留证。设备允许时优先覆盖小屏与大屏 iPhone。暂时无法实测的项目保留待验。Windows 回环地址仅限本机，不能直接在手机访问。不要为验收修改系统证书、打开公网端口或上线。费用相关行为同时遵循[取数与回执说明](information-costs.md)。
