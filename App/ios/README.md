# 小吉终端 iOS 2.1.0

`ProjectSnow.xcodeproj` 是单窗口 iPhone 应用。开发目标暂定 iOS 16.0，Swift 5 语言模式，版本号与构建号独立。最低支持范围要由真机结果确认。默认标识 `com.projectsnow.mobile.ios` 待发行团队核准。没有登记开发者账号、预置签名或预填商店编号。

[中国大陆送审材料](../docs/2.1.0/ios-china.md) · [隐私与真机验收](../docs/2.1.0/ios-acceptance.md)

## 先做离线验证

以下命令从仓库根目录运行。Python 3.12、Node 24 和 uv 已在 Windows 使用过。首次装依赖可去掉 `--offline`。这些命令不启动应用，不访问用户站点，不向模型发送请求。

```sh
node --test App/public_frontend_src/tests/ios-bridge.test.mjs App/ios/Tests/WebBridge.test.mjs App/ios/Tests/FileExport.test.mjs
uv run --offline --python 3.12 App/ios/Tools/check_project.py
uv run --offline --no-project --python 3.12 python -B App/ios/Tests/test_resources.py
uv run --offline --no-project --python 3.12 --with cryptography --with httpx python -B App/ios/Tests/line_contract.py
uv run --offline --no-project --python 3.12 python -B App/ios/Tools/prepare.py
uv run --offline --no-project --python 3.12 python -B App/ios/Tools/prepare.py --check
```

- `check_project.py` 校验 PBX 文件引用、共享 scheme、plist、签名环境及 Swift 语法树。它不加载 UIKit 或实际编译。
- Node 测试覆盖网页适配、应用注入的真实 JS、分块导出和页面保存提示。事件与原生行为由内存夹具模拟。`line_contract.py` 调用仓库中的凭证签发函数生成临时测试信封，覆盖普通和中转线路、时限、清除和恢复。测试值只经进程内存或标准输入传递。
- 资源测试在临时目录完成。准备脚本只复制已有开发图标到被忽略的 `App/ios/Generated`，不改动输入。此包不含已审核的生产角色素材，Release 预检会拒绝。

## 在受控 Mac 上构建

先按 [Apple 当次要求](https://developer.apple.com/app-store/submitting/)选择 Xcode。需要 Xcode 命令行工具和 Python 3.10 以上。工程中的校验阶段使用 `/usr/bin/python3`。首次使用 Xcode 前先生成素材目录。

```sh
cd App/ios
python3 Tools/prepare.py
swift test
xcodebuild -project ProjectSnow.xcodeproj -scheme ProjectSnow -list
xcodebuild -project ProjectSnow.xcodeproj -scheme ProjectSnow -configuration Debug \
  -destination 'generic/platform=iOS Simulator' -derivedDataPath "$PWD/DerivedData" \
  CODE_SIGNING_ALLOWED=NO build
```

`swift test` 运行 Foundation 策略包的 XCTest。模拟器构建只验证应用编译和资源处理。它不会自动安装或启动。运行时产品域名固定，联调应指向获准的隔离服务和合成账号，并使用受信任的 HTTPS。不可通过修改证书校验、放开来源或借用生产会话来通过测试。隔离服务须部署实际集成的共用页面、账号、收件箱及与候选一致的资源。

### 真机与签名

1. 核对团队权限、显式 App ID、Bundle ID 和协议。为实际标识配置 Push Notifications、Associated Domains 与对应描述文件。使用 `Config/Local.xcconfig` 指定本机 `DEVELOPMENT_TEAM`、经核准的 `PRODUCT_BUNDLE_IDENTIFIER`、`CURRENT_PROJECT_VERSION`、`SNOW_STORE_ID`。这份文件不入库，私钥和会话也不得写入其中。
2. Debug 使用 `development` 推送 entitlement 和 `sandbox` 注册环境。TestFlight 和正式归档用 Release 的 `production`。归档后检查实际签名、Bundle ID、entitlements、隐私报告和资源摘要，再填写候选回执。工程不含上传或放行命令。
3. 按 [Apple 通行密钥说明](https://developer.apple.com/documentation/AuthenticationServices/supporting-passkeys)，站点需在 `/.well-known/apple-app-site-association` 提供对应的 `webcredentials.apps` 项。核对真实 App ID 前缀和 Bundle ID，检查 HTTPS、无重定向和系统关联结果。账号服务基准只支持 `web/android/desktop` 平台值，现阶段保留网页兼容登入路径。设备名称和通行密钥单独实测。
4. 商店记录创建后填真实数字编号。检查更新只在用户操作时[按编号查中国大陆商店](https://developer.apple.com/library/archive/documentation/AudioVideo/Conceptual/iTuneSearchAPI/LookupExamples.html)，验证 Bundle ID 和版本后显示说明、稍后更新与商店入口。未配置或查无版本时不自动催更。

## 素材输入

开发和审核包使用不同的干净构建目录。已生成的目录只允许按原清单重复核验，换包时保留旧目录和审核记录。Release 使用人工复核过的输入，先在独立工作目录准备以下 JSON，再传给 `python3 Tools/prepare.py --reviewed "$MANIFEST"` 和 `python3 Tools/prepare.py --check --release`。

| 字段 | 约束 |
| --- | --- |
| `schema_version` | `project-snow-ios-resident-1` |
| `pack_version`、`review_ref` | 版本与已批准的脱敏回执编号。工具只能核格式，需由审核人核实际范围和到期时间 |
| `icon` | 含 `source`、`bytes`、`sha256` 的对象。正式图标需要已授权、1024 × 1024、无透明通道的 RGB PNG |
| `assets` | 非空数组，每项含 `source`、`public_url`、`bytes`、`sha256`。源路径相对于清单所在目录，不能向上查找。目标路径与同版本网页完全一致 |

随包数据限制为 Android 认可目录下的 PNG、WebP、JSON 和 atlas。每个文件至多 16 MiB。页面传入精确路径，原生只用清单摘要找文件并复核长度及 SHA-256，不接收文件系统路径。缺失、损坏或未命中返回空结果，由调用方按同源正式路径加载。静态资源的网页版本和随包版本必须一致，不能把未版本化的易变地址绑定到旧数据。Token、脚本、样式、HTML、接口返回、私人文件都不属于该包。

## 对接边界

- 主页面固定 `https://snow.xiaob.dev/` 或 `/index.html`，保留片段路由。官网和隐私说明通过系统浏览界面打开。项目介绍和百炼公开计价说明只接受固定完整地址，由主页面的用户点击打开，不接收查询参数或跳转目标。服务商和语音 Key 的查找、额度异常说明在应用内展示，返回后保留输入。自定义中转仍可填写，地址不会被当作外部导航。验证子框仅允许 `challenges.cloudflare.com`，原生拒绝子框消息。用户通过 WKWebView 的文件选择器选取 JPEG、PNG 或 WebP 静态图片。网页在本机预览，经用户确认后向小吉终端提交所选原文件，由服务端去除定位等元数据后交给所选模型服务。拒绝网页实时摄像与录音权限。
- 登录、线路服务、托管复用、聊天、面对面分页、记录、音频合成和异常对账由共用网页与服务处理。原生不接收聊天正文。只有玩家单独确认[本机后台来信](LocalLetters.md)后，原生才可在许可范围内请求生成新信。关闭应用并不会延长线路的保存期限。以原站 HttpOnly cookie 和 IndexedDB v4 保持同源。APNs、系统音频会话、Keychain、键盘、安全区、快照遮挡、更新和受信任资源由原生控制。
- 共用端导入 [ios-bridge.mjs](../public_frontend/modules/ios-bridge.mjs)。读取账号及选择本机空间后，先 `await ios.session(account, accountSpace.name)`，再恢复线路。切换时重新绑定，离开旧空间时 `ios.leave()`。页面就绪后安装 `ios.listen({v2:host.v2, openRoom, inbox, pause, resume, audio})`，切勿伪装成 Android `SnowPhone`。新模块接线后由共用端重建资产清单。
- 本机限时线路只存服务器返回的密封信封和既有的型号、到期等字段。iOS 用 `ios.saveLine/loadLine/clearLine` 替代本机线路的 localStorage 读写，失败时提示未保存，不能回落到持久化明文副本。临时凭证与配对仍按网页的当前会话规则使用，托管句柄通过账号复用。换线、断开时保留原有服务端作废顺序。钥匙串按安装隔离本机线路、提醒偏好、另行确认的本机来信许可及不含正文的待查回执，使用 [WhenUnlockedThisDeviceOnly](https://developer.apple.com/documentation/security/ksecattraccessiblewhenunlockedthisdeviceonly)。格式检查不证明信封有效性，服务端仍须校验用户、到期及作废时间。
- 播放起止调用 `ios.audio(true/false)`，收到 `interrupted`、`routeLost` 或 `pause` 时断开原音源，在内存保留本句话的解码结果和播放位置。`resumeAvailable` 不启动声音。玩家手动继续后才激活音频会话，从原位置接着听或选择跳过，不重复合成。离开会话、换账号、清除记录或系统回收进程会丢弃续播位置。仅已成功写入本机的录音可在重开后回放。使用 `ios.image(path)` 取 data URL，`ios.asset(path)` 取 Response，空值时按原流程加载。
- APNs 通知自定义字段只取 `event_id`。点击后，网页用已绑定会话 `GET /public/v2/notifications/events/{event_id}`，比对返回的编号、类型与房间，再由共用端补收并检查本机可见性。失败跳收件箱。禁用通知仍按当前账号补收。

### APNs 登记与撤销

原生只向同源 `/public/v2/notifications/apns/` 下的固定端点发 JSON POST，要求有效登录会话、Origin 和 `X-Snow-Record-Session`。钥匙串按本次安装保存账号范围、会话编号和本次同意编号。即使是同一个账号，换登录会话也必须重新同意。旧测试版仅含账号范围的选择和待撤销项不能证明目标会话，升级时不继承，也不借当前会话猜测旧目标。请在账号中结束不再使用的会话。

1. 用户确认，系统授予权限且提供设备令牌后，`permit` 携带安装标识、本次同意编号和令牌字节的 SHA-256 摘要申请一次性登记许可。服务端只存带密钥的摘要及关联会话、到期信息。许可有效 90 秒，申请本身不会开通或替换推送。
2. 原生重新核对会话和同意编号，`register` 携带安装标识、同意编号、许可编号、推送环境和设备令牌。原生不把令牌写入文件或交给 JS，服务端加密保存有效登记。收到 204 才确认登记。成功后，同一安装或令牌此前的待登记许可失效。旧服务不支持许可时，原生会报告失败。
3. `revoke` 使用安装标识、目标会话编号和同意编号。离线时保留待确认状态。后续同账号有效登录可以重试撤销该项，不能借此登记。服务端仅处理该账号、该安装、该目标会话和该次同意的登记与待登记许可。确认前不覆盖旧的撤销记录。退出登录或会话过期后，服务端还会独立停止投递并随会话清理。

迁移 `20261226_0024` 只增加登记许可表。旧接口仍接受原登记参数，按本次会话和安装撤销。无许可的旧登记不能覆盖已有的新授权。密钥轮换时，服务端重封有效登记并作废旧密钥下的待登记许可。应用回退时保留增量表。

## 来信推送与本机到时查看

来信推送和本机到时查看分别征得同意，共用系统通知许可。前者依赖 APNs 和服务端登记，后者只交给本机系统定时。两种开关都不会启动模型，也不会改变后台来信的付费授权。已在「通讯线路」同意的后台来信仍可能产生费用。

注入接口限可信顶层主文档和已验证的登录会话。沿用 `notifications` 查询本机对当前账号的推送选择。收到 `notifications` 事件、绑定成功或回前台后，共用页面重新读取状态。

| 注入调用 | 约定 |
| --- | --- |
| `call('noticeState', {})` | 只读，不申请权限，不登记。返回 `permission`（`allowed`、`denied`、`unknown`）、`registration`（见下文）和 `reminder`（当前会话已选本机提醒且系统允许）。未绑定时返回 `null`。 |
| `call('reminder', { enabled: true })` | 由用户主动开启，先弹应用确认框，随后请求系统许可。钥匙串仅保存本次安装下的会话绑定摘要。 |
| `call('reminder', { enabled: false })` | 关闭本机到时查看，撤销待发项、已送达项和本机选择。 |
| `call('reminder', { at })` | 仅接受整数毫秒。`0` 撤销本次计划并保留选择。其余须在未来 130 分钟内，单次、无声，新计划覆盖旧计划。返回 `true` 表示本机已接受操作，是否展示由系统决定。 |

`registration` 只描述本机来信推送。`off` 为关闭，`pending` 为正在登记，收到 Apple 令牌后仍需等服务端确认。当前登记收到 204 才变为 `ready`。系统或服务端登记失败显示 `failed`，撤销尚未确认显示 `revoking`，同一账号回前台时重试。旧请求的回执不能改变新会话状态。

共用页面按当前时区和安静时段选择截止时刻。规则变更、收到来信、取消或到期时，页面撤销或重算。原生核对当前绑定、系统许可和剩余时间，页面离开、换号、退出或检测到系统禁用时取消计划，过期不补发。通用文案只提醒打开查看，明确可能还没有新消息。通知不含账号、会话、角色或正文，点击后核对当前页面和登录会话，符合条件时打开收件列表。系统接手后，应用挂起期间无法在实际展示前重查安静时段和远端会话，系统也可能推迟或抑制展示。

真机验收请使用合成账号和获准的隔离服务。交叉检查两种提醒、系统拒绝和后台计费选择，核实本机提醒单独启用时没有推送登记。覆盖登记或撤销断网后恢复、短时间替换与取消、安静时段边界、切换会话、后台关闭权限以及锁屏点击。核实没有多余提示、旧账号内容或模型请求。离线 XCTest 和注入脚本测试不能证明系统实际投递。

## 跨设备消息提醒

这项选择独立于来信推送、本机到时提醒和后台付费授权。先加入账号记录同步，前台完整同步成功后，再到「我的 → 显示与通知」单独开启。原生需要再次确认和系统通知权限。换号、退出、检测到权限被拒绝时关闭，暂停同步时停查，待前台获得新的同步位置。

- 云记录使用独立的只读 `BGAppRefreshTask`，与已授权的本机来信任务使用不同的标识和上下文。进入后台后申请最早 15 分钟后执行，系统按[后台任务调度规则](https://developer.apple.com/documentation/backgroundtasks/choosing-background-strategies-for-your-app)决定是否运行和实际时间。锁屏保护数据不可读、系统禁用刷新或任务过期时不读取记录。24 秒为本地截止上限。应用回前台即取消，不保证准点或被强退后送达。
- 每次应用退到后台，都需要当前页面用该次交接编号确认最近一次成功同步的位置。回到前台、暂停同步、清空记录、换号或受保护存储保存失败即停用旧交接。暂停或撤销仍未确认时，前台恢复会再次尝试。
- 只向本站的 `GET /public/v2/records/notifications` 发送已确认的同步游标。使用当前登录 Cookie 和匹配的记录会话，拒绝重定向。返回值限 32 KiB。应用不把游标交给浏览器事件，不写日志，不读取或保存正文。服务器只返回其他设备的候选房间、类别和时间，不触发消息生成或费用。
- 只提醒开启后、最近六小时的合格新消息。按本机的免打扰时段与群静音设置过滤，消息发送和任务执行时分别判断。在本机钥匙串保留会话、位置、时间、免打扰与静音组配置，不通过 iCloud 同步。确认位置后合并成一条无正文的本机通知。点击发出一次性票据，当前会话在前台完成同步后核对本机房间、消息时间和来向。只有唯一匹配才进对应会话，多房间、未找到或证据不足时进入收件列表。换号、页面跳转、用户正在输入或处理中不强行切换。没有明确房间的到时提醒只打开收件列表。
- 若本次更新超出三页、超过 96 个房间或历史已重置，停查并等待下一次前台同步。无论后台是否成功，原有聊天记录同步继续工作。测试细目见[双端验收](../docs/2.1.0/ios-acceptance.md)。

## 手动保存文件和分享图片

备份、恢复码、群聊文本与图片、收藏、故事及离线反馈共用 `ui/parts.js` 的保存入口。iOS 用户先在应用内确认名称和大小，再在系统文件选择器选择目标。只有选择器报告一个文件已保存，网页才收到 `saved`。保存到云盘后的上传进度由所选服务负责。取消时保留离线反馈草稿。若应用中断或旧版外壳缺少此能力，请先检查「文件」再决定是否重试，确认备份可用后再清除记录。Android 和浏览器维持现有下载方式，发起下载后提醒核对文件。

群聊 PNG 可以在原生确认框另选「分享图片」，再由玩家在[系统分享面板](https://developer.apple.com/documentation/uikit/uiactivityviewcontroller)选择目标。原生会校验扩展名、媒体类型、PNG 签名和首个区块标记。成功完成时只返回 `shared`，不向网页返回接收者、路径或平台信息，不能据此确认对方已经收到。文本、恢复码和备份只显示保存选项。系统报告中断时请先检查目标，不自动再次发送。

加密备份使用 [Apple 文件类型声明](https://developer.apple.com/documentation/uniformtypeidentifiers/defining-file-and-data-types-for-your-app)登记扩展名 `.snow`，类型为 `com.projectsnow.mobile.backup`。仅通过应用内的文件选择器导入，仍需校验内容、大小和口令。应用不会接管外部的打开文件请求。

原生只接受可信主文档发起的单份 JSON、SNOW、TXT、PNG 导出，不开放 `blob:` 导航。文件名、扩展名、媒体类型和大小由原生再次检查。上限为 80 MiB，加密备份允许额外 51 字节的已有封装。通过设备端确认后，网页每次发送最多 8 KiB，收到确认才发送下一块。应用按偏移量核验完整长度，在独立受保护的临时目录暂存，使用系统选择器复制，网页拿不到目标路径。任何包含明文聊天或恢复码的文件都应只保存到用户信任的位置。

完成、取消、超时、网页切换、重新绑定会话或进入后台时结束本次导出并释放暂存文件。应用重新启动时清理专用的临时导出目录。原生确认时限两分钟，传输与选择目标分别限时五分钟。

请在受控 Mac 上运行 `swift test`，再用合成记录在真机复核以下步骤。

1. 分别保存明文和加密备份，在「文件」核实文件名与大小，回到应用的「核对备份」一栏点「核对文件」。导出文本和群聊 PNG 后查看文件。
2. 用本机临时位置测试 PNG 分享和保存，核实界面、结果及取消行为。禁止将真实聊天或恢复码作为验证材料。在应用确认和系统选择器两个阶段分别取消。核实没有成功提示、未残留暂存文件，下一次仍可正常保存。
3. 使用接近上限的合成备份，覆盖低空间、切换账号、前后台切换和进程重启。确认不会把前次结果交给新会话。实测本机目录及每个拟支持的文件提供方，尤其留意外部提供方在切换应用时的中断行为。

## 待实测范围

Windows 检查没有证明 Xcode 编译、Apple 签名、通行密钥、登录挑战、共用端全链路、照片权限、WebGL、前后台恢复、系统中断、APNs 实送、国区链接或商店审核通过。隐私清单为工程初稿，送审前需对照最终数据流、SDK 和归档报告复核。未获得真实授权和完整实机回执前保留发布锁。
