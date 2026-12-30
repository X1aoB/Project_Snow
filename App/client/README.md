# 小吉终端桌面版 2.1.0

Windows x64 内测候选使用当前用户的一键安装包。正常启动直接访问[小吉终端](https://snow.xiaob.dev/)，无需本机 API、网页服务或单独下载素材。登录、自选线路、图片选择、备份和同步沿用网页流程。图片是否能发送取决于已部署网页、线路和模型的共同支持。内测包未签名，请只在隔离环境用测试数据验收。

## 记录和通知

- 保留应用标识 `com.projectsnow.mvp` 和包名 `project-snow-desktop`。正式站点使用应用数据目录下的 `project-snow-desktop/profiles/public-v1` 和 `persist:site-v1`。本地预览版的根目录、Cookie 和数据库保持原状。桌面版不自动读取、合并或上传预览数据。
- 需要旧档时，保留旧版和完整备份。先在旧版导出，再在新版「账号与记录」使用「核对备份」。确认格式、账号与同步范围后才导入。老格式无法识别时保留原件，不要改名后强行导入。账号云记录与本机导入分别授权。
- 在「显示与通知」开启网页提醒后，再允许本次应用运行显示系统通知。网页负责免打扰、会话和静音规则，提醒不含聊天正文。点击提醒由网页核对当前会话，窗口恢复焦点。可在「小吉终端 → 停用本次通知」撤回。系统设置、专注模式和 Windows 快捷方式都会影响实际投递，见 [Electron 通知说明](https://www.electronjs.org/docs/latest/tutorial/notifications)。关闭桌面窗口后不运行独立收件或模型任务。账号托管来信另行管理。
- 断网或服务故障时显示本地恢复页。恢复连接只打开首页。已发送的请求请先核对记录和用量，避免重复发送。素材校验失败时联网重试。多项文件持续损坏时，保留个人数据并使用同版可信安装包修复。

## 构建与复验

从 `App/client` 运行。Windows 复验使用 Node 24、npm 11、项目 Python 3.12 测试环境和 7-Zip 的完整 `7z.exe`。将 `$python`、`$base`、`$seven` 设为本机绝对路径。`$base` 直接包含已核验的 Android 2.0.0 公开衍生包 `pack.json` 与 `resident`。其重建方式见[移动包说明](../mobile/PERSONAL.md)。

**2.1.0 隔离候选**请使用[候选资源操作步骤](../docs/2.1.0/candidate-resources.md)，并保留同一份资源锁供[两种 Mac](../docs/2.1.0/mac-desktop.md)复验。下方普通网页命令执行审核过的网页提交中的公开页面指纹脚本。请先设置 `$revision` 为该完整提交号，`$lockPath`、`$winReceipt` 为输入和输出目录外未使用的绝对文件路径。

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$env:ELECTRON_SKIP_BINARY_DOWNLOAD = '1'
try { npm ci --no-fund --no-audit } finally { Remove-Item Env:ELECTRON_SKIP_BINARY_DOWNLOAD }
node node_modules/electron/install.js
npm audit --audit-level=high
npm test
npm run smoke:brand
node tools/pack.cjs --base $base --revision $revision --python $python
$checked = node tools/pack.cjs --verify --base $base --revision $revision --python $python --lock $lockPath | ConvertFrom-Json
$checked | ConvertTo-Json -Depth 4
& $python -I -B -X utf8 test/public_site.py
```

核对并单独保留上述来源、入口、资源和索引摘要与 `lockSha256`。在已核对的同一环境继续。换机时用原始锁文件和已核准的摘要。若 `generated` 或锁本身已更换，应先回到来源核验步骤。

```powershell
$pin = @('--payload-lock', $lockPath, '--payload-sha256', $checked.lockSha256)
if (Test-Path -LiteralPath $winReceipt) { throw 'Preserve previous receipt' }
node tools/package-win.cjs --preflight @pin
$oldDiscovery = $env:CSC_IDENTITY_AUTO_DISCOVERY
try {
    $env:CSC_IDENTITY_AUTO_DISCOVERY = 'false'
    npm run package:win -- @pin
} finally {
    $env:CSC_IDENTITY_AUTO_DISCOVERY = $oldDiscovery
}
$result = node tools/verify-win.cjs --seven-zip $seven @pin
$result | Set-Content -LiteralPath $winReceipt -Encoding utf8NoBOM
$file = Join-Path dist ($result | ConvertFrom-Json).installer
node tools/check-payload.cjs --artifact $file --receipt $winReceipt @pin
```

- `--lock` 要求显式输入，复核基线和指定提交的全部归档内容后才创建新锁。独立 `--verify` 只检查当前素材的一致性。Windows 打包、解包验证、Mac 预检和打包均要求原始锁与独立摘要。打包工具还会复核暂存应用中的索引和素材。最后一条命令只读核对原生验证回执和实际安装包，可在另一台机器执行，无需启动安装器。请保留可信原生回执，摘要匹配不能证明签名或用户安装结果。
- `npm test` 使用合成资源与临时密钥。覆盖路径和来源、权限、逐件修复、离线复用、更新签名、大小、平台、过期及回退。测试密钥仅留在进程内。
- `npm run smoke:brand` 在真实 Electron 的临时配置中阻断联网。合成新旧网页依次读取同一份 IndexedDB v4 和本地设置，测试重连、隐私页边界、合成写入、单张文件、外站阻断及资源拦截中断。可选的 `PROJECT_SNOW_SMOKE_SCREENSHOT` 只保存本地恢复页。
- `test/public_site.py` 从索引记录的提交导出实际指纹网页，在隔离回环测试服务上打开登录和自选线路。Chromium 网络处于离线模式，页面和 API 的测试映射只在未打包的测试脚本中。若测试服务尝试调用模拟模型，复验失败。
- Windows 输出位于 `dist/Xiaoji-2.1.0-win32-x64-unsigned.exe`。验证工具只解包，检查安装器与应用的 PE、ASAR 文件清单和内容、安全开关、资源摘要，再从临时目录启动包内主程序 `--verify-offline`。该模式使用新配置、隐藏窗口和离线网络。程序不执行安装、卸载、发布或签名。保留工具返回的 SHA-256、字节数和网页提交。更换输入前分别归档 `generated` 和 `dist`。封包工具拒绝覆盖已有 `generated`。
- `npm start` 需要已生成素材，正常模式会连接正式网站。不要将其用于无人值守的隔离测试。`npm run smoke:preview` 只适用于历史预览检出和相应本机服务。

## 来源与素材

主窗口只允许正式站点首页、隐私页和官网。Turnstile 的脚本与子框架限于指定挑战地址。经确认的固定链接使用系统浏览器。禁止任意新窗口、系统协议、摄像头、麦克风、屏幕采集、剪贴板读取和任意路径访问。图片及记录文件沿用浏览器单次文件选择。主页面只能读取冻结的 `window.SnowDesktop` 元数据，包含 `v: 1`、`platform` 和 `version`。无原生方法或 Node 接口。默认浏览器安全策略与证书验证保持启用，见 [Electron 安全指引](https://www.electronjs.org/docs/latest/tutorial/security)。

封包工具固定比对旧索引摘要和全部输入字节。只增加所选网页提交中带校验指纹的公开静态文件。档案、配置、接口响应、用户内容、原始 Data 和测试服务不能进入包内。二进制素材为 `generated/resident/resources.bin`，安装位置为 `resources/resident/resources.bin`。偏移、长度、SHA-256、网页提交和版本入口写入 `generated/index.json`，随应用进入受完整性校验的 `app.asar`。启用 ASAR 独占加载，禁用 Node 启动模式和检查器参数。

线上文档选择当前入口或回退入口。主进程通过 [Electron 的进程内调试接口](https://www.electronjs.org/docs/latest/api/debugger) 只订阅索引中的精确静态地址，不启动远程调试端口。仅处理无 Range 的 GET 子资源。浏览器直接处理主文档、账号和业务请求，保留 Chromium 的 Cookie、Origin、流和同源检查。未收录的新版本按正常网页资源加载。

本地每次按需读取并校验对应区段。损坏时先核对已有修复副本，再从同一正式网址匿名取回对应文件，拒绝重定向、超限和摘要不符。并发相同请求合并，每次运行最多尝试修复 32 MiB。新副本按摘要写入独立目录，原安装包保持只读。可在「关于与本机素材」查看本次命中和修复统计。

## 签名、升级与回退

安装包尚未获发行签名。内测的 `shell/updates.cjs` 中发行公钥和平台身份均为空。点击「检查应用更新」或「下载上一版」时只解释原因，用户确认后才能打开官网。不会自动检查、下载、执行程序或更改当前安装。

正式发行前，维护者需在独立审核中固定 Ed25519 公钥的 SPKI DER Base64，以及 Windows 签名证书 DER 的 SHA-256 或 macOS Team ID。私钥不得进入此工程。清单建立在同源 `/downloads/desktop/{platform}/{arch}/current.json`，仅支持 Windows 的 `win32/x64` 和 macOS 的 `darwin/x64`、`darwin/arm64`。

| 清单内容 | 约束 |
| --- | --- |
| 外层 `data`、`signature` | 标准 Base64，分别表示原始 UTF-8 JSON 字节和对这些字节的 Ed25519 签名。外层不超过 16 KiB |
| `schema`、`appId` | `project-snow-desktop-updates-1` 与 `com.projectsnow.mvp` |
| `platform`、`arch` | 精确匹配当前运行程序 |
| `issuedAt`、`expiresAt` | Unix 秒，最长 90 天，最多容许签发时间超前 5 分钟 |
| `current` 及可选 `previous` | 各含三段数字 `version`、`file`、`bytes`、小写十六进制 `sha256`、纯文本 `notes` |
| 安装文件 | 与清单同目录，文件名为 `Xiaoji-{version}-{platform}-{arch}.exe` 或 `.dmg`。上限 1536 MiB |

更新只接受更高版本。手动回退要求已装版本与签名清单中的当前版本一致，并且上一版更低。确认前显示版本、来源、大小、更新说明和「稍后再说」。下载使用无凭据请求，先核对字节数和摘要，再验证 Windows Authenticode 签名及签名证书指纹，或 macOS 代码签名和 Gatekeeper 结果。验证通过后在用户所选目录发布文件，保留旧包且拒绝同名覆盖。安装仍需用户操作。校验失败、取消或断网均保留当前版本。

## 放行前的人工验证

请在独立干净系统实测首次安装、覆盖升级、回退、卸载保留数据、任务栏与开始菜单、通知点击恢复对应会话、系统禁用和免打扰、登录挑战、已选线路和四类聊天图片。核对登录前后及不同账号的本机记录、旧档核对与云同步范围。用真实签名候选核对发行身份和回退包，保存具体回执。自动化通过不代表已安装、签名、发布或完成人工验收。
