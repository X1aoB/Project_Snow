# 小吉终端 Android 2.1.0 候选构建与核验

正式包名沿用 `com.projectsnow.mobile`，`versionCode=13`。调试包采用独立标识和本地入口，不能用于覆盖安装。开发包、隔离预览和正式候选分开构建。只有 `release.py sign` 会读取既有 Windows 签名身份。所有步骤均在本地执行，不上传、不连接生产环境。

## 2.1.0 的来信与通知

- 账号托管线路在「通讯线路」单独确认费用。账号服务负责生成，手机只核对会话与许可、分批读取已送达来信。通知任务只发起同源 GET，请求中只使用当前站点的会话 Cookie。手机不把本机线路密钥转为账号托管。关闭手机提醒后，仍需在「通讯线路」撤销账号来信许可才能停止账号服务。
- 登录后，开启「我的 → 聊天 → 她们主动发消息」，保存本机线路并选定型号。到「我的 → 手机通知与来信 → 开启本机后台来信」核对服务商、中转站名、型号和费用，点「确认开启」。点「取消」保持关闭。随时可在同一处选择「关闭本机后台来信」。关闭后不再安排新调用，已发送的请求仍可能产生费用，结果不明时只查原回执。
- 本机许可与通知、常驻提醒和云记录分别管理。关闭通知或停止常驻提醒后，本机仍可能按计划付费生成来信。账号托管与本机模式互斥。仅本次会话的线路和配对订阅不支持本机后台来信。
- 许可须与当前登录、凭据、服务商及型号一致，上限为这条已保存线路的实际剩余有效期。保存 30 天的线路可持续到该凭据失效，不在第 7 天续签。换线、换型号、退出、撤销或到期后需重新确认。旧的限时许可不会自动转为新版许可。
- 两条路径互斥。滚动两小时内最多三次，角色不同，间隔至少三十分钟。系统通知授权单独管理。仅打开系统通知、查看许可或点击来信，都不会调用模型。无须开启云记录即可接收账号来信。
- 免打扰期间不生成，也不补发错过的请求。本机计划可跨过夜间免打扰，在未来 26 小时内安排下次检查。超过原时刻 15 分钟只重排计划。独立页面先核对账号和本机持久化状态，取得写锁后才能请求当天的签名状态，刷新失败时停止。已发出但结果未知的请求保留原记录，不能盲目重试。
- Android 通过带网络条件的持久作业及本机计划的非精确闹钟恢复检查，重启解锁后复核权限。系统省电、锁屏、网络和作业配额可能延迟投递。前台收件服务每次最长 150 分钟，结束后交给系统调度。系统强停、授权失效、Android 10 进程结束等情况仍遵循下文的停止保护。
- 锁屏提醒不含正文。每封信按事件及消息标识去重，前台和后台共用消息收据。账号收件游标只在处理完相应事件后前移。手机后台不保存来信正文。

### 本机来信的授权边界

新版 Android 通过 `SnowPhone.localLetterConsent` 声明能力。服务器在 `proactive_messages.letters.local_notice_version` 声明 `phone-local-cost-1` 后才能新开。本机前台在 `registerLocalLetter` 注册确认页，原生菜单使用当前页面的挑战值和一次性随机标识调用 `confirmLocalLetter`。页面关闭、账号变动、计划被替换或超时都会让旧确认失效。独立后台页面没有确认接口。

用户明确确认后，前台通过 `POST /public/v2/rendezvous/consent` 申请独立的来信许可。新签名域只适用于 `/public/v2/letters`，不授权预约消息或其他功能。前台仅在账号隔离区保存本机许可，后台只能读取并核验。回传的 `phoneLetterConsent` 只包含版本、一次性标识、结果以及同意时的计划标识、执行时间和授权别名。原生端核对登录范围和同一计划后才能安排作业。服务商、型号、中转地址、凭据、许可令牌和聊天内容均不进入此桥。关闭时原生端先撤销排期，再用 `forgetLocalLetter` 清除前台许可。

以下 2.0.0 存档中的「手机通知与应用更新」为旧入口名。2.1.0 的应用更新和通知入口均在「手机通知与来信」。

## WebView 与照片

不需要替换系统 WebView 或 Trichrome。支持文档启动脚本时在启动阶段安装受限桥。缺少该接口时，仅在 APK 内与构建清单匹配的入口预告能力，页面加载后由原生环境完成握手。旧入口继续使用各自的兼容脚本。独立后台页面拒绝未知脚本、跨站导航和重定向。证书检查、同源要求、媒体用户手势、Cookie 与存储边界维持原设置。

输入法已缩小窗口时 `--phone-ime` 为零，仅对剩余遮挡补偿 CSS 像素。原生层关闭强制反色，语音、动作显示和翻页由公共网页处理。用户点击受支持的图片入口后才能选择一张静态 JPEG、PNG 或 WebP，原图限制 12 MiB、长边 8192 像素、总计 2400 万像素。只读取本次选择的文档，无相册遍历权限。需分别在 WebView 91 和当前版本真机核对输入法、深色模式、四类聊天、通知与音频。

## 正式候选与更新文件

在干净的最终提交上从仓库根目录运行。需要 Python 3.12、项目测试依赖、兼容 JDK、Android SDK 36、Build Tools 35.0.0、离线 Gradle 8.14.3 缓存和已核验的 Robolectric 框架包。`$python`、`$jdk`、`$sdk`、`$jars`、`$base` 均为绝对路径。将 `GRADLE_USER_HOME` 和 `ANDROID_USER_HOME` 指向隔离的本地构建环境。`$base` 是只读的 Android 2.0.0 公开资源目录，直接包含 `pack.json` 和 `resident`。索引 SHA-256 固定为 `ba78f4b717f1f3ede1652c13370d3abc8d6cdbc288916be3eaf0d3fdaf995ed5`。重建时保留原 3,911 项，逐项核对摘要，新增文件只能来自当前正式网页提交。

以下命令使用 PowerShell 7.3 以上。为本次运行选用全新的 `$work` 绝对路径，可放在忽略的 `App/mobile/out` 下。保留既有审核记录、历史安装包和候选。先将 `$revision` 与待验收的完整提交号比对。`pack` 只接受已经提交的正式选择器 `config/public_frontend_release.json`，要求 `current` 和 `2.1.0`。`--reference` 可选，仅导出供隔离回环测试使用的配套后端和网页。

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$env:JAVA_HOME = $jdk
$env:ANDROID_HOME = $sdk
$env:ANDROID_SDK_ROOT = $sdk
$tools = Join-Path $sdk 'build-tools/35.0.0'
$tool = 'App/mobile/personal/release.py'
$revision = git rev-parse HEAD
$src = @('--revision', $revision, '--base', $base)
$pack = Join-Path $work 'pack'
$reference = Join-Path $work 'reference'
$receipt = Join-Path $work 'unsigned-audit.json'
$candidate = Join-Path $work 'signed-candidate'
$delivery = Join-Path $work 'delivery'
$report = & $python -I -B -X utf8 $tool pack $pack @src --reference $reference | ConvertFrom-Json
$index = $report.index
$report | ConvertTo-Json -Depth 5
& App/mobile/android/gradlew.bat -p App/mobile/android --offline --no-daemon --max-workers=2 -PpersonalRelease=true -PentryScreens=true "-PphonePack=$pack" "-PreleaseIndex=$index" "-PandroidJars=$jars" :app:assembleRelease :app:testReleaseUnitTest :app:lintRelease
& $python -I -B -X utf8 $tool audit $receipt @src --index $index --tools $tools
```

核对网页提交、入口、资源总数、公开网页 `bundle_sha256`、索引、测试和 lint 报告。审计固定读取 `App/mobile/android/app/build/outputs/apk/release/app-release-unsigned.apk`，检查包名、版本、权限、调试与测试标志、文件对齐、原生代码中的资源摘要、桥接脚本和每个资源。回执还记录完整未签名 APK 摘要、所有 ZIP 文件内容的汇总摘要和预期证书。另存原始回执和命令返回的 `receipt_sha256`，在独立审核记录中固定后者。构建或审核输入变化时换新目录重做，不能根据待验文件临时填入摘要。

通过签名前审核后，在原 Windows 签名环境中把 `$receiptSha` 设为单独保存的审核摘要。下列命令会重建正式索引，复查用于签名的 APK 副本和回执，再调用原有密钥。原身份不完整或证书不符时停止。不得生成新密钥或改用开发签名。

```powershell
$pins = $src + @('--tools', $tools, '--jdk', $jdk, '--receipt', $receipt, '--receipt-sha256', $receiptSha)
& $python -I -B -X utf8 $tool sign $candidate @pins
```

签名后核验 v2、v3 各自的唯一签名者、旧版固定证书和未签名前后全部 ZIP 文件内容。候选目录只包含 APK、`release.json` 和 `SHA256SUMS.txt`。单独记录签名输出的 `sha256`，作为之后的 `$apkSha`。在原提交上复验，检查实际签名候选后再生成交付目录。

```powershell
& $python -I -B -X utf8 $tool verify $candidate @pins --apk-sha256 $apkSha
& $python -I -B -X utf8 $tool feed $delivery @pins --candidate $candidate --apk-sha256 $apkSha
& $python -I -B -X utf8 $tool verify $delivery @pins --apk-sha256 $apkSha --with-feed
```

`feed` 复用原签名 APK，不访问密钥。`current.json` 只包含旧客户端读取的 `version`、`package`、`code`、`sha256`、`signer_sha256`、`debuggable` 和 `apk_bytes`。官网应只提供如下两个同源、无重定向的文件，避免暴露本地审核记录。

- `/downloads/android/Xiaoji-2.1.0-13.apk`
- `/downloads/android/current.json`

在本地候选中先放置并核对 APK，再放置清单。`personal_webview.py` 复测正式候选时传入 `--release-base $base --release-revision $revision`。`run_channel_tests.py` 的 `--candidate` 和 `--feed` 分别指向交付目录中的 APK 和清单，同时传入 `--base`、`--receipt`、`--receipt-sha256` 和 `--apk-sha256`。第 12 版 APK 摘要必须与 2.0.0 既有回执一致。按 `--help` 补齐第 9 至 12 版输入、框架包和隔离测试路径。自动化结果不能替代实际安装验收、人工审核或生产放行。

## 开发包本地构建与复验

从仓库根目录运行。使用 Android SDK 36、Build Tools 35.0.0、兼容 JDK、Python 3.12 和项目测试依赖。将 `$python`、`$buildTools`、`$base`、`$jars` 设为本机绝对路径。离线构建需先备好 Gradle 缓存和已校验的 Robolectric 框架包。可用下方 2.0 存档的 `pack.py` 命令重建 `$base`，该目录应直接包含 `pack.json` 和 `resident`。开发工具固定核对旧索引摘要，逐项核对原文件，并从指定的完整网页提交生成新增资源。选择尚不存在的 `$pack` 和 `$reference` 绝对路径，放在仓库忽略目录或独立测试目录。

```powershell
$revision = git rev-parse HEAD
$report = & $python -I -B -X utf8 App/mobile/personal/development.py pack $pack --base $base --revision $revision --reference $reference
if ($LASTEXITCODE) { throw 'pack failed' }
$index = ($report | ConvertFrom-Json).index
Push-Location App/mobile/android
try {
  .\gradlew.bat --offline --no-daemon --max-workers=2 -PpersonalRelease=true -PentryScreens=true "-PphonePack=$pack" "-PdevelopmentIndex=$index" "-PandroidJars=$jars" :app:testReleaseUnitTest :app:assembleDebug :app:assembleRelease :app:lintRelease
  if ($LASTEXITCODE) { throw 'build failed' }
} finally { Pop-Location }
$unsigned = "App/mobile/android/app/build/outputs/apk/release/app-release-unsigned.apk"
& $python -I -B -X utf8 App/mobile/personal/development.py verify $unsigned --index $index --tools $buildTools
if ($LASTEXITCODE) { throw 'verification failed' }
Push-Location App
try {
  & $python -B -X utf8 -m pytest -q mobile/tests/test_personal_assets.py mobile/tests/test_personal.py mobile/tests/test_preview.py
  if ($LASTEXITCODE) { throw 'fixture tests failed' }
  node --test mobile/tests/*.test.mjs
  if ($LASTEXITCODE) { throw 'bridge unit tests failed' }
} finally { Pop-Location }
```

核对报告中的网页提交、入口与索引。验证工具复查版本、权限、对齐、原生脚本及全部打包文件。外部回环测试可向 `personal_webview.py` 传入 `--development-index $index`，匹配的后端在 `$reference`，不进入 APK。正式签名工具不会接受开发索引。测试构建和自动化结果不能代替真机与人工验收。

浏览器冒烟测试的 `$runner` 是与该浏览器匹配的 Playwright JavaScript 包目录，`$browser` 是浏览器可执行文件。下面的测试直接使用刚与 APK 逐字节核对过的桥接文件。分别使用隔离的 Chromium 91 和当前内核运行。脚本在内存中提供测试页面及样式，拦截其余请求，覆盖延后握手、启动握手、图片手势和键盘布局。无需登录或选取本机照片。

```powershell
node App/mobile/tests/phone_bridge_smoke.cjs "$runner" "$browser" App/mobile/android/app/src/release/assets
```

---

## Android 2.0.0 存档

以下仅记录旧版操作及原有发布流程。限时托管许可、资源数量、版本号和原签名命令只适用于 2.0.0。

应用沿用 com.projectsnow.mobile。打开后直接访问[小吉终端](https://snow.xiaob.dev/)。官网、游戏首页和更新无需配对。账号、云记录、个人线路和付费功能继续按各自授权使用。

## 从上一版覆盖更新

打开「我的 → 手机通知与应用更新 → 检查应用更新」，或从官网下载安装包 `Xiaoji-2.0.0.apk`，选择「更新」。旧应用在这次更新确认框中可能仍显示内部序号。完成更新后，设置、下载和安装提示只显示版本号，例如 2.0.0。出现卸载提示请取消并核对安装包。不要卸载或清除数据。安装来源只对可信文件授权。升级首次加载前会清除旧站点专属通行 Cookie，保留账号会话和本机记录。即使旧授权在本机已不可读，也无需恢复绑定。

## 手机上怎么用

- 返回键或侧滑先收键盘、菜单、弹窗，小聚保留结束确认。新网页、#143 和 #142 上的普通聊天返回首页，刚回首页时不显示退出提示。已在首页时首次有效返回显示「再划一次退出」，两秒内再次返回才退到桌面。离开首页或切到后台后重新计数。
- 「我的」里可看云记录状态并「立即同步」。登录并确认本机记录参与后，网页负责上传、拉取和去重。恢复时请求检查，未确认加入、暂停或离线时需等条件满足。通知许可不会代替云记录授权。
- 在「手机通知与应用更新」开启角色消息通知。按 [Android 通知许可](https://developer.android.com/develop/ui/compose/notifications/notification-permission) 要求确认。正在阅读的会话、静音群和免打扰时段保持安静。通知不含聊天正文，锁屏内容还受系统隐私设置控制。
- 登录并启用云记录后，可另选「开启云消息后台检查」。成功同步并取得游标后，手机约每 15 分钟检查一次已有云消息。切屏或熄屏不重置截止时间。分页有次数、流量和时间预算，失败或达到预算后续查，按会话合并提醒。
- 支持新版网页且已有个人主动来信计划时，可单独自愿开启「来信到时提醒」。这个提示默认关闭，不需要云记录，只表示到时可打开终端检查。单独选择它不会调用模型或产生费用。计划撤销、换号、免打扰或已收到消息等情况会阻止重复提醒。
- 「手机通知与应用更新」中的「开启常驻后台提醒」会显示检查状态，通知栏可随时停止。后台有工作时，用户可开启最长 150 分钟的限时收件，结束后仍由系统安排。请同时检查 Android「角色消息」「后台运行状态」通道，以及系统对本应用的后台、锁屏和免打扰设置。
- 需要在离开应用后接到新的主动来信时，在「我的 → 账号与记录」登录，首页下滑打开「通讯线路」。本机线路需选择限时保存，账号托管线路需主动选择「允许 2 小时」，可以随时停用，到期不自动续期。仅本次会话的线路不能独立恢复。
- 在「我的 → 聊天」开启「她们主动发消息」，检查「主动消息免打扰」，再到「我的 → 手机通知与应用更新」开启常驻并单独确认后台主动来信。无需开启云记录。每次计划都要重新核验有效的线路授权、费用许可和剩余额度，可能调用你的 API 并产生费用。单独允许系统通知不会开通该功能。
- 每个会话保留一张通知卡，按已送达的气泡累计。点击、已读或划走后从下批重新计算。多条群消息使用群聊总数，不给最后一位发言者挂上全群数量。App 内未读以实际聊天存档为准，划走卡片不替你阅读。普通到时提醒和状态条不计入消息数。
- 从通知回到应用时，如果出现「暂时只读，正在恢复或另一个标签页正在使用」，可以先等待。原页面取回写入权限后会继续打开会话。如果启动超过 30 秒，请优先等待当前页面恢复。「重新连接」会重新加载页面，未保存到本机的内容可能丢失。已发送的请求请先核对记录和用量。
- 新网页就绪后，离开时保存并让出写锁。Android 只在网页明确交接，或先前页面已销毁时使用同一存储空间中的独立受限页面。原页面仍在且没有交接时不抢写，部分 WebView 在切屏后会冻结页面。任务过期、权限不足、账号变化、锁冲突或不能恢复线路时不会强行生成。已发请求状态未知时暂停后台主动来信，回应用核对原请求和用量。
- 「检查应用更新」从同站点读取 /downloads/android/current.json。确认新版本后可以选择下载。应用会校验包名、证书、递增版本、文件大小和 SHA-256，安装需经你确认。也可用「从手机文件更新」选择可信的新包。
- 从问候窗口进入官网。独立窗口只读取 30 个指定的同源静态文件，不带登录凭据，不提供游戏桥。开启动效后角色自动轮换，不支持动效的设备显示静态角色。点击游玩回到原窗口，更新用顶部「检查应用更新」。

## 资源和更新范围

应用内置 3,911 个经摘要核验的文件。主入口 /app.d5b4db52fe7918f4.js 及依赖共 138 项，另保留 #146、#145、#143、#142、#141 的差异文件 19、14、31、50、3 项及素材 3,656 项。网页文档、公告、账号接口及声音复刻的可用角色列表由站点提供。应用只按同源精确路径读取本地文件，重名依赖必须字节一致。首次升级清理 WebView HTTP 缓存，保留 IndexedDB 和账号 Cookie。

- 当前候选网页、#146 的 `/app.877248a1b7e045cb.js`、#145 的 /app.6d125ef8d8ea621e.js 和 #143 的 `/app.42718b24e5de1fbb.js` 各自处理语音、口型、返回、草稿、就绪及切屏状态，手机不叠加旧脚本。#143 不支持独立后台主动来信。
- 回退至 #142 `/app.178ff6c66ed461f7.js` 时，网页继续负责语音与退出。手机在生命周期脚本之外补上 `site-142.js` 的普通聊天直返首页、输入框「发点什么」以及 `site-sync.js` 的同步兼容。
- #141 `/app.5de4ad2374527506.js` 使用 `site-141.js` 处理生命周期和退出语音，继续沿用旧聊天到列表层级，并追加同步兼容。上述两个旧网页均不提供个人到时计划。
- 其它入口不追加上述代码，需由网页处理语音、同步、可见性和设备事件。手机仍提供键盘布局、通知、文件交接、返回事件和启动遮罩兜底。

## Android 后台限制

与前两次发布权限一致。后台收件使用 `RECEIVE_BOOT_COMPLETED`、`FOREGROUND_SERVICE` 和 `FOREGROUND_SERVICE_DATA_SYNC`。它们用于解锁后重新安排已授权工作和显示限时收件服务。开机不会自行启动前台服务。没有申请精确闹钟、唤醒锁或忽略电池优化的权限。

用户在前台明确启动的 [dataSync 收件服务](https://developer.android.com/develop/background-work/services/fgs/service-types)负责到期网络收件和同步，不能在开机时自行启动。单次至多运行 150 分钟，授权失效、无任务或系统通知超时后停止。[Android 15 及以上的系统额度](https://developer.android.com/develop/background-work/services/fgs/timeout)会限制同类服务后台时长，通常为每 24 小时累计 6 小时。在 [Android 14 及以上](https://developer.android.com/about/versions/14/behavior-changes-all)解锁状态下，用户可以划掉部分常驻通知。要停用请点「停止后台提醒」或在应用内关闭。

[非精确闹钟](https://developer.android.com/develop/background-work/services/alarms/schedule)与 [JobScheduler](https://developer.android.com/reference/android/app/job/JobInfo.Builder#setMinimumLatency(long)) 共同调度，按原绝对时刻核对。系统处于[休眠或待机](https://developer.android.com/training/monitoring-device-state/doze-standby)、网络不足、后台受限或[作业配额不足](https://developer.android.com/about/versions/16/behavior-changes-all)时可能延后或跳过。主动来信只接受未来 130 分钟内的计划，最多迟到 15 分钟。重启后系统允许时可恢复有效计划，不承诺准点、永久常驻或厂商推送。

[系统任务管理器停止应用](https://developer.android.com/develop/background-work/services/fgs/handle-user-stopping)可能不发送回调，系统安排的作业仍可能唤起进程。Android 11 及以上会在恢复收件前核对本次授权后的[主进程退出记录](https://developer.android.com/reference/android/app/ActivityManager#getHistoricalProcessExitReasons(java.lang.String,int,int))和可用的[强停标志](https://developer.android.com/reference/android/app/ApplicationStartInfo#wasForceStopped())，避免较晚退出的网页渲染进程掩盖用户停止。记录缺失或系统无法区分主动停止和移除任务时暂停后台提醒，需本人重新确认。可以在「我的 → 手机通知与应用更新」查看原因。

Android 10 缺少退出历史接口。应用进程结束后，后台主动来信需要重新开启，已单独授权的只读云消息检查保持原设置。应用不会规避系统强停或请求忽略省电限制。

## 首次安装与隐私

在 Android 10 或更新系统上安装后，直接打开小吉终端。登录旧账号可继续使用个人记录。切换账号、退出登录、撤销授权或手动停止时，后台收件仍须遵守原有账户和费用边界。

角色声音仅供年满 18 周岁的用户。若要使用，从「我的 → 角色声音」接入自己的百炼线路，并查看计费提示。开启自动合成语音会消耗百炼额度。普通文字聊天无需配置声音。

旧版已保存的加密配对材料不会被读取、传输或用于计费。桌面快捷方式已移除，若系统保留旧固定快捷方式，点击它也会正常进入首页。请勿卸载或清除应用数据来处理临时网络故障。


## 更新与官网兼容

设置界面读取 `versionName`，更新提示读取清单的 `version`，格式均为三段数字。升级顺序仍由同包名、同证书的 `versionCode` 判断，当前为 12。即使名称相同也能升级，不接受相同或更小的内部代码。下一次正式版本可使用 2.0.1，并继续递增内部代码。

更新通道从同源 `/downloads/android/current.json` 和 `/downloads/android/Xiaoji-2.0.0-12.apk` 直接读取，不跟随重定向。保存到用户设备的下载文件名由官网和网关提供，不改变旧客户端查找的路径。

内置官网沿用固定 30 项站点路径，不读取视频和海报。只有用户点击 `https://snow.xiaob.dev/official/#trailer` 时才交给外部浏览器。页面不获得应用的登录信息或更新权限。

## 重建与签名

在包含上述六个网页提交和安卓历史的干净检出中操作。使用 Gradle wrapper 8.14.3、Android SDK 36、Build Tools 35.0.0、兼容的 JDK、Python 3.11 及项目公共和测试依赖。浏览器回归另需 Pillow、Playwright、Chromium 与 WebKit。`$media` 指向已核验的 PhoneLab/Media，`$wardrobe` 指向对应版本的公开换装衍生目录。指定全新的绝对路径 `$pack`、`$reference` 和 `$newDestination`。打包工具会读取固定的 Git 提交，不会切换分支。必须先提交并通过验证才能签名。下方命令从仓库根目录执行，变量由本机设置，`$chrome` 和 `$webkit` 是对应浏览器的可执行路径。

```powershell
& $python -I -B -X utf8 App/mobile/personal/pack.py $pack --media $media --wardrobe $wardrobe --reference $reference
Push-Location App/mobile/android
.\gradlew.bat -PpersonalRelease=true -PentryScreens=true "-PphonePack=$pack" :app:testReleaseUnitTest :app:assembleRelease :app:lintRelease
Pop-Location
$unsigned = "App/mobile/android/app/build/outputs/apk/release/app-release-unsigned.apk"
& $testPython -I -B -X utf8 App/mobile/tests/personal_webview.py --apk $unsigned --media $media --reference $reference --output "$results/current-chromium" --engine chromium --browser $chrome
& $testPython -I -B -X utf8 App/mobile/tests/personal_webview.py --apk $unsigned --media $media --reference $reference --output "$results/current-webkit" --engine webkit --browser $webkit
& $testPython -I -B -X utf8 App/mobile/tests/personal_webview.py --apk $unsigned --media $media --reference $reference --output "$results/current-audio" --engine chromium --browser $chrome --native-audio
& $python -I -B -X utf8 App/mobile/personal/release.py $newDestination --jdk $jdk --tools $buildTools --candidate
```

`--candidate` 不生成更新清单。`--reference` 额外导出匹配版本的测试后端到包外，供回环测试使用。签名后用实际 APK 替换 `$unsigned` 复测。分别以 `$reference`、`$reference-public146`、`$reference-prior`、`$reference-deployed`、`$reference-rollback`、`$reference-legacy` 对应的新版、#146、#145、#143、#142、#141 运行六组浏览器测试，使用不同输出目录。`--native-audio` 在 Chromium 中解码合成 WAV，使用真实音源及静音输出验证停止和结束事件。常规模式使用可控音频时钟。传入原始第 6 版 APK、#141 快照并追加 `--baseline` 可复现旧问题。`-PentryScreens=true` 启用 Android 15、16、17 的 Robolectric 页面回归测试。它只使用本地测试数据，无需模拟器或手机调试。首次运行会下载测试依赖，也可用 `-PandroidJars=<目录>` 指向已校验的本地框架包。

交付目录只包含 APK、版本记录、校验摘要及可选的更新清单。原证书只能由既有 Windows 签名环境在本机使用，缺失时停止。不要将签名材料、授权文件或密钥加入交付物、仓库或日志。打包流程不发布应用或修改生产环境。


需要复现主页面冻结、写入权交接及慢启动时，另见[隔离来信验证](tests/offline_device/README.md)。该测试有独立应用标识和合成数据，仅用于离线验收。

使用 `--quality` 复测高像素密度首页、Spine 切换、进入会话与拆分来信。新版网页回归另可指定 `--surfaces` 运行首次登录引导、放大字号、方向定位、输入法、切换、多人额度提示与跨日检查。用 `--tour-probe web`、`--tour-probe no-css` 和 `--tour-probe app` 留下不附加手机脚本、停用手机样式和完整适配的对照。云记录追加 `--sync-only`，个人到时计划分别用 `--invitation standalone` 和 `--invitation cloud`。每次使用独立输出目录。签名后用 `App/mobile/tests/run_channel_tests.py --help` 查看从三组历史客户端升级、下次语义版本提示和后台任务的隔离测试参数。自动化仅验证本地映射、浏览器或框架行为，真机安装、厂商调度及人工验收需另行确认。
