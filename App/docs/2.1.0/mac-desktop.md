# 小吉终端 2.1.0 · macOS 独立 DMG

Apple 芯片选 `arm64`，Intel 选 `x64`。两种架构沿用 [桌面版](../../client/README.md) 的网页、离线素材、账号隔离与更新协议。应用标识保持 `com.projectsnow.mvp`，包名保持 `project-snow-desktop`。正常启动会连接 [小吉终端](https://snow.xiaob.dev/)，断网时显示恢复页。安装包只预置静态素材，离线时无法发送消息。

**当前进度**　Windows 上已完成双架构配置预检、真实公开衍生包复验与合成测试。尚未生成原生 DMG，未使用 Apple 账号、开发者证书或公证服务。两种 Mac 的安装、启动和回退都待实测。内测代码仍未配置发行公钥和 Team ID。本文不授予上传、签名或发布权限。

## 准备隔离构建目录

在每种架构的 Mac 上使用独立干净检出，从 `App/client` 运行。建议 Node 24、npm 11 和项目 Python 3.12 测试环境。准备 Git、Xcode 命令行工具和本机图形会话。首次准备依赖时，npm、Electron 及 electron-builder 的 DMG 工具可能需要下载。构建使用锁定依赖和已安装的本机 Electron。换架构请另建目录，避免沿用旧的 `node_modules/electron/dist`。

在现有的独立 Mac 构建环境准备依赖。已安装并核对过对应架构的依赖时，可跳过前两条安装命令。

```sh
set -eu
npm ci --no-fund --no-audit
node node_modules/electron/install.js
npm test
node --test mac/*.test.cjs
npm run smoke:brand
```

### 选择资源来源

**隔离候选**　按[本机候选资源](candidate-resources.md)先生成并核对一份桌面资源。Mac 使用相同 HEAD，逐字节复制 `client/generated` 和独立锁文件。设置 `PAYLOAD_LOCK` 为锁文件绝对路径，`PAYLOAD_SHA256` 为已核准并另行保存的 `lockSha256`，直接进入下一节。无需再次导出普通网页。隔离资源只供预检与本机 ad-hoc 构建，`--release` 会拒绝。

**已审核的普通网页**　使用独立的新检出。`BASE` 指向只读、已审核的 Android 2.0.0 公开衍生目录，内含 `pack.json` 和 `resident`。`WEB_REVISION` 为已审核的网页完整提交号，`PYTHON` 为项目 Python 的绝对路径。`PAYLOAD_LOCK` 指向独立目录下尚不存在的文件，不能放在输入或资源包内。

```sh
node tools/pack.cjs --base "$BASE" --revision "$WEB_REVISION" --python "$PYTHON"
node tools/pack.cjs --verify --base "$BASE" --revision "$WEB_REVISION" --python "$PYTHON" --lock "$PAYLOAD_LOCK"
"$PYTHON" -I -B -X utf8 test/public_site.py
```

保留核验结果中的来源、入口、归档和索引摘要，另行保存核对过的 `lockSha256`。将该值设为 `PAYLOAD_SHA256`，勿从待检文件现算现填。普通网页可使用与客户端不同的已审核提交。已取得上述资源及锁的另一个构建目录可直接使用同一份摘要。单独运行 `npm run check:resources` 只验证目录内的一致性。

### 预检、本机构建和交叉核验

以下命令从 `App/client` 继续，在 macOS 运行。Windows 或 Linux 只运行预检，手动选择 `arm64` 或 `x64`。两种架构的资源锁和摘要相同。

```sh
set -eu
arch=$(node -p 'process.arch')
npm run package:mac -- --preflight --arch "$arch" --payload-lock "$PAYLOAD_LOCK" --payload-sha256 "$PAYLOAD_SHA256"
npm run package:mac -- --arch "$arch" --payload-lock "$PAYLOAD_LOCK" --payload-sha256 "$PAYLOAD_SHA256"
image="dist/Xiaoji-2.1.0-darwin-$arch-adhoc.dmg"
node tools/check-payload.cjs --artifact "$image" --receipt "$image.json" --payload-lock "$PAYLOAD_LOCK" --payload-sha256 "$PAYLOAD_SHA256"
```

- `--preflight` 检查 electron-builder 合并后的配置、最小权限、代码提交与打包素材。在 Mac 还检查 Electron 版本、主程序和框架的 Mach-O 架构、所需工具。Windows 或 Linux 可以用已生成素材分别传入 `--arch arm64`、`--arch x64`，结果中 `native: false` 仅表示跨平台预检。
- 默认产物为 `dist/Xiaoji-2.1.0-darwin-<arch>-adhoc.dmg` 和旁边的 `.dmg.json`。应用使用本地 ad-hoc 签名，无可信开发者身份或安全时间戳。此模式下不启用 Hardened Runtime，磁盘映像未签名、未公证，仅供构建机隔离测试。禁止将测试包改名上架。遇到 Gatekeeper 拦截时保留结果，使用正式签名候选复验。
- `dist/.mac-<arch>-*` 保存独立暂存内容。不要分发其中的应用、压缩包、离线测试配置或失败的映像。换输入前分别归档 `generated`、输出和回执。程序拒绝覆盖同名 DMG 或回执。默认禁用 electron-builder 发布和差量更新。

## 构建时核对的项目

1. 仅在指定暂存目录移除与 Electron 原件逐字节相同的示例应用，随后生成 ASAR 完整性记录。移除 builder 默认加入的 HTTP 和本地网络例外、摄像头和麦克风提示说明。主程序和辅助进程的权限清单仅留 V8 所需的 JIT。保留桌面版的沙箱、Cookie 加密和 Electron 安全开关。
2. 打包前后检查应用标识、版本、可执行文件及框架架构、图标、ASAR 文件清单、受保护的头摘要、应用源码与素材索引、素材字节数和 SHA-256。应用签名完成后，第二次构建直接将其放入 DMG。
3. 用 `hdiutil verify` 校验映像，只读挂载，核对应用与 `/Applications` 链接，比较包内应用与暂存应用的代码目录摘要。用映像中的程序执行 `--verify-offline`，以新配置和隐藏窗口核对恢复页、素材读取、平台、架构及 Electron 版本。卸载映像后重新计算 SHA-256。未通过验证时不输出最终回执。
4. 验收时留存原始锁文件、`lockSha256`、`client.commit`、`client.clean`、`payload.source`、`payload.index`、`payload.sha256`、安装包文件名、字节数、SHA-256、签名摘要、`notarized` 与 `launch`。复核工具只读回执与实际映像，不挂载或启动程序。独立保存原生构建结果，复核工具不替代签名、公证和原生验收。

## 获准后制作发行候选

仅在独立审核已将 Ed25519 公钥和 macOS Team ID 固定到 [更新模块](../../client/shell/updates.cjs)，且已获准使用指定 Apple 身份并向 Apple 提交应用与 DMG 时执行。构建账号的钥匙串需有 Developer ID Application 身份和可用的 notarytool 凭据配置。用 `SNOW_MAC_IDENTITY_SHA1` 指定本机证书选择用的 40 位大写十六进制指纹，`SNOW_MAC_NOTARY_PROFILE` 指定钥匙串配置名。私钥、口令、证书和签名日志不得入库。

```sh
npm run package:mac -- --arch "$arch" --release --preflight --payload-lock "$PAYLOAD_LOCK" --payload-sha256 "$PAYLOAD_SHA256"
npm run package:mac -- --arch "$arch" --release --payload-lock "$PAYLOAD_LOCK" --payload-sha256 "$PAYLOAD_SHA256"
image="dist/Xiaoji-2.1.0-darwin-$arch.dmg"
node tools/check-payload.cjs --artifact "$image" --receipt "$image.json" --payload-lock "$PAYLOAD_LOCK" --payload-sha256 "$PAYLOAD_SHA256"
```

预检不提交公证，也不能证明钥匙串身份有效。实际发行构建要求客户端检出干净。签名启用 Hardened Runtime 和时间戳，验证 Apple 证书链、证书类型、固定团队、应用标识及权限。先提交已签应用的 ZIP，获批后给应用装订票据，再生成并签署 DMG，独立提交 DMG 公证。每次均需返回 `Accepted`、通过 `stapler validate` 和 Gatekeeper 验证。超时或结果不明时停止，在原钥匙串配置下核对 `notarytool history` 与对应提交状态。任何失败都保留暂存产物，禁止盲目重提或改用内测包放行。

## 更新与人工回退

| 设备 | 正式包文件名 | 签名清单地址 |
| --- | --- | --- |
| Apple 芯片 | `Xiaoji-2.1.0-darwin-arm64.dmg` | `https://snow.xiaob.dev/downloads/desktop/darwin/arm64/current.json` |
| Intel | `Xiaoji-2.1.0-darwin-x64.dmg` | `https://snow.xiaob.dev/downloads/desktop/darwin/x64/current.json` |

清单按[桌面版更新协议](../../client/README.md#签名升级与回退)另行审核和签署。用完成公证装订后的最终映像计算大小和摘要。回执文件不能直接当更新清单。没有已验收的上一版时省略 `previous`。点击「检查应用更新」只接受更高版本。「下载上一版」要求当前安装版本与清单当前版相同，且上一版更低。用户确认后才下载，依次核对清单签名、有效期、架构、安装包大小和摘要、团队签名及 Gatekeeper。下载拒绝覆盖同名文件，不会自动安装。未配置发行信任时，这两个入口仅提示原因，用户确认后可打开官网。

在隔离的 Mac 上逐项记录结果，使用合成测试账号和数据。

- **首装与退出**　从可信来源取得签名候选，核对回执，打开 DMG，将「小吉终端」拖入「应用程序」并推出映像。从应用程序启动，检查 Dock、菜单、通知授权与撤回、免打扰、点击恢复和登录挑战。关闭窗口后点击 Dock 应重开窗口。要完全退出使用 ⌘Q。
- **升级与回退**　保存旧 DMG 和完整备份，先核对备份。退出后仅替换应用，再检查账号隔离、IndexedDB v4、素材、图片选择、备份和同步范围。按原步骤换回同架构已验收的旧包，再验一次。缺少可信旧包时明确标记该项待验。
- **故障与卸载**　测试断网、摘要错误、取消、过期清单、错误架构、重名文件。确认原应用与数据可用。卸载时退出并只移除应用，保留 `~/Library/Application Support/project-snow-desktop/profiles/public-v1`、预览目录与备份。旧预览版记录由用户导出、核对后再导入。

## 本次离线证据

Windows 上以客户端 `3455e55c9eca77e1e9af6ffedb09b8ce9cb2a9b1` 和网页 `81324cb747022389d0aae16bcb032d9492c93555` 复验。两种架构的预检均返回 3,987 项、504,712,128 字节，素材 SHA-256 为 `fc467afe972cd899c76458d57f11f332c1f08c1062777d866a4a2781cd98f244`，索引 SHA-256 为 `7224e0ab91d3d82b3437e09ad1683ff6bbae8b3f68fd0ff5bd530bb47717d3fc`。发行预检因缺少审核过的公钥和团队标识而停止。桌面套件共 28 项通过，含 11 项 Mac 专测。另用合成 Mach-O 头和模拟图标分别装入实际桌面源码、完整索引和素材，使用 ASAR 工具、builder 的完整性计算和 Electron 安全开关读写工具复核两套目录，均通过。Apple 命令仅模拟返回值。自动化结果不替代原生构建、发行签名或人工验收。
