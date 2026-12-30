# 小吉终端 2.1.0 本机候选资源

在独立工作树的 `App` 目录执行。使用 PowerShell 7.3 以上、Node 24 和已安装项目测试依赖的 Python 3.12。将 `$py` 指向该 Python 可执行文件，将 `$base` 指向只读的 Android 2.0.0 公开衍生目录，其中直接包含 `pack.json` 和 `resident`。基线索引 SHA-256 应为 `ba78f4b717f1f3ede1652c13370d3abc8d6cdbc288916be3eaf0d3fdaf995ed5`。

保留已有的候选和封包。选择新的 `$candidate`、`$phone` 目录，并使用尚未生成 `client/generated` 和 `ios/Generated` 的检出。构建到复验期间保持 HEAD 不变。整合提交或换工作树后，按新的完整提交重新生成。

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$revision = git rev-parse HEAD
$candidate = "runtime/candidate-210-$revision"
$phone = "runtime/phone-210-$revision"
$lockPath = Join-Path (Get-Location).Path "runtime/desktop-$revision.lock.json"
& $py -I -B -X utf8 scripts/prepare_candidate_210.py --output $candidate
& $py -I -B -X utf8 scripts/prepare_candidate_210.py --output $candidate --verify

$common = @('--revision', $revision, '--candidate-210', $candidate)
$android = & $py -I -B -X utf8 mobile/personal/development.py pack $phone --base $base @common | ConvertFrom-Json
$desktop = node client/tools/pack.cjs --base $base --python $py @common | ConvertFrom-Json
$checked = node client/tools/pack.cjs --verify --base $base --python $py @common --lock $lockPath | ConvertFrom-Json
$ios = & $py -I -B -X utf8 ios/Tools/prepare.py @common | ConvertFrom-Json
$images = & $py -I -B -X utf8 ios/Tools/prepare.py --check @common | ConvertFrom-Json

$expected = Get-Content -Raw -Encoding UTF8 "$candidate/candidate.json" | ConvertFrom-Json
foreach ($report in @($android, $desktop, $checked, $ios, $images)) {
    $ui = $report.candidate
    if ($ui.app_version -cne '2.1.0' -or $ui.source_commit -cne $revision -or
        $ui.entry -cne $expected.entry -or $ui.asset_count -ne $expected.asset_count -or
        $ui.bundle_sha256 -cne $expected.frontend.bundle_sha256 -or
        $ui.ui_assets_sha256 -cne $expected.sha256.'ui-assets.json') { throw 'candidate differs' }
}
if ($desktop.index -cne $checked.index -or $desktop.sha256 -cne $checked.sha256 -or
    $checked.lockSha256 -cne (Get-FileHash -Algorithm SHA256 -LiteralPath $lockPath).Hash.ToLowerInvariant() -or
    $ios.index -cne $images.index -or
    $android.files -ne $desktop.files -or $ios.reviewed -ne $false) { throw 'pack differs' }
@($android, $checked, $ios) | ConvertTo-Json -Depth 4
```

## 锁定同一份 Windows 和 Mac 素材

生成锁文件时，工具重新导出指定提交的 UI，复核 2.0.0 基线原件，重算索引并逐项验证 `client/generated`。锁文件记录来源、入口、基线、索引和归档摘要、数量、大小与候选证明。保留上一步的输出、原始锁文件和 `generated`。把核准的 `lockSha256` 另记在本机验收记录。异机复验时从该记录取得摘要，不要用待验文件自身的摘要代填。换输入要重新核准。工具拒绝覆盖旧锁，隔离候选的网页提交必须与本次客户端 HEAD 一致。

从上述 `App` 目录继续，使用与锁文件对应的检出，且 `client` 已有锁定依赖。以下四条检查命令均不生成安装包。两条 Mac 命令在 Windows 上只做跨平台预检。需要原生构建时见 [Mac 操作说明](mac-desktop.md)。

```powershell
$pin = @('--payload-lock', $lockPath, '--payload-sha256', $checked.lockSha256)
node client/tools/package-win.cjs --preflight @pin
node client/mac/package.cjs --preflight --arch arm64 @pin
node client/mac/package.cjs --preflight --arch x64 @pin
node --test client/test/payload-lock.test.cjs client/test/windows-payload.test.cjs
```

已配置 Windows x64 本机 Electron、构建工具和 7-Zip 后，可在隔离环境继续。把 `$seven` 指向绝对路径 `7z.exe`，使用空的 `dist`。以下命令保留未签名安装包及从中解包、离线启动后得到的 JSON 回执。

```powershell
$winReceipt = Join-Path (Get-Location).Path "runtime/desktop-$revision-win.json"
if (Test-Path -LiteralPath $winReceipt) { throw 'Preserve previous receipt' }
$oldDiscovery = $env:CSC_IDENTITY_AUTO_DISCOVERY
Push-Location client
try {
    $env:CSC_IDENTITY_AUTO_DISCOVERY = 'false'
    npm run package:win -- @pin
    $verified = node tools/verify-win.cjs --seven-zip $seven @pin
    $verified | Set-Content -LiteralPath $winReceipt -Encoding utf8NoBOM
    $installer = Join-Path dist ($verified | ConvertFrom-Json).installer
    node tools/check-payload.cjs --artifact $installer --receipt $winReceipt @pin
} finally {
    $env:CSC_IDENTITY_AUTO_DISCOVERY = $oldDiscovery
    Pop-Location
}
```

最后一步只读安装包、锁和原生回执，可在相同版本的独立客户端检出复核。它检查平台、架构、离线启动结果、素材证明、文件名、大小和 SHA-256，不执行安装器。保留原生回执的可信来源，单凭 JSON 和一致的摘要不能证明签名、实际安装、网页全量离线可用或人工批准。Windows 解包复验及 Mac 原生构建仍需各自执行。

## 可选的 iOS Debug 角色素材

需要测试本机素材读取时，在尚无 `ios/Generated` 的独立检出中，用下面两条命令替换上方生成 `$ios`、`$images` 的两行。复用同一个 `$common`、完整 HEAD 和只读 `$base`。两种包使用同一个 Xcode 资源目录，工具不会覆盖另一种包。省略 `--android-pack-200` 保留原有候选图像模式。

```powershell
$ios = & $py -I -B -X utf8 ios/Tools/prepare.py @common --android-pack-200 $base | ConvertFrom-Json
$images = & $py -I -B -X utf8 ios/Tools/prepare.py --check @common --android-pack-200 $base | ConvertFrom-Json
if ($ios.index -cne $images.index -or $ios.reviewed -ne $false -or
    $ios.android_200.index_sha256 -cne 'ba78f4b717f1f3ede1652c13370d3abc8d6cdbc288916be3eaf0d3fdaf995ed5' -or
    $ios.android_200.added -le 0) { throw 'iOS Debug media differs' }
$ios.android_200
```

[打包工具](../../ios/Tools/prepare.py)固定核对 Android 2.0.0 索引摘要，再逐个校验选中素材的字节、类型与完整 SHA-256。仅接受 [SnowPolicy.mime](../../ios/Core/SnowPolicy.swift) 允许的精确路径和 PNG、WebP、JSON、atlas。单文件最多 16 MiB，清单最多 4 MiB。相同网址须字节一致，冲突即中止。按内容摘要存储，同一内容只落一份。候选图标与 UI 来源仍取自完整 HEAD。清单的 `android_200` 另记基线提交、索引摘要、新增网址数、重合网址数和按网址合计的字节数。只有带完整输入的 `--check` 同时重验两个来源。单独 `--check` 检查生成目录。

固定基线有 3,911 个网址，其中 3,654 个符合筛选，按网址合计 495,689,781 字节。包括动态立绘 1,655、衣橱 613、角色包 546、表情包 726、场景 108、头像与品牌图 6。用 `added + shared` 核对选中网址总数。最终清单的 `files` 还包括候选独有的图像。

**运行时边界**　[联系人头像](../../public_frontend/app.js)可经 `ios.image` 读取。[动态立绘和衣橱读取器](../../public_frontend/modules/character-stage/resources.mjs)通过 `ios.asset` 取数据后再次核对大小与摘要。只有传给[原生桥](../../ios/Resources/WebBridge.js)的受限同源精确路径才可能命中，缺失或校验失败时回退网络。普通网页图片不会自动改走桥接。[动态立绘入口索引与控制模块](../../public_frontend/modules/character-stage/approved-source.mjs)、网页、脚本、样式和接口仍由站点提供。收录数量不能推算真机命中率。真机验收需分别记录首次打开联系人、切换角色、切换服装时的本机读取与网络回退次数。

合成回归可运行 `python -m pytest -q tests/test_ios_candidate_media_210.py ios/Tests/test_resources.py`。调试包保持 `reviewed=false`，单独执行 `python ios/Tools/prepare.py --check --release` 应失败。此步骤不改变素材审批状态或应用的功能配置。

## 核验范围

- 每次显式传入 `--candidate-210`，工具都会从 HEAD 重建隔离页面、运行离线合成 API 探针并复核输入目录。只选择 `ui-assets.json` 列出的指纹网址，再逐项比对完整 SHA-256。入口取自本次生成器校验过的 `/app.js` 指纹映射。候选目录中的 HTML、接口环境、原始清单和 API 数据不会进入资源包。
- Android 和桌面端保留原基线及回退入口，只合并摘要相同的重名资源。Android 的 `$android.index` 用于[开发包构建和未签名 APK 复验](../../mobile/PERSONAL.md)。如需独立联调目录，可在生成 Android 包时另传 `--reference <新目录>`。该目录须位于包和输入目录之外，导出的指纹资源需与候选完全相同。
- 桌面端的 `--verify` 与全部候选参数一起使用时，还会从基线和候选重算整个索引并复核归档。单独 `--verify` 保留原有的一致性检查，不能生成锁。两个系统的打包入口均要求锁和独立摘要。Mac `--release` 拒绝隔离候选。
- iOS Debug 默认仅保留原生策略允许的候选 PNG 和 WebP 图像，用指纹图标生成图标目录。可选素材模式另见上节。清单中 `reviewed` 保持为 `false`。带候选参数的 `--check` 会复验来源和完整输出，`--release` 与 `--reviewed` 均不能用于候选。应用运行时仍由同源页面提供脚本和样式。

省略 `--candidate-210` 时保留原来的各端素材输入方式。以上操作不修改 2.0.0 发行选择器或签名规则，不访问正式服务或生成发布凭据。资源校验不能代替真机测试、人工审核和正式放行。
