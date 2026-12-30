# 2.1.0 跨端回归

所有命令从独立检出的 `App` 运行。使用 Python 3.12、Node 22 以上和合成夹具。桌面验收沿用锁定的 Electron 版本。离线检查不登录真实账号、不接入个人运行库、不调用付费模型，也不启动签名或发布工具。

## 选择检查

- 改动手机代码或 iOS 共用桥会运行浏览器、前端和便携 Python 检查。单独修改 pytest 模块只需对应测试环境。与数据库迁移、网关或镜像混合提交时，仍须完成这些变更对应的检查。
- `frontend-contracts` 覆盖网页代码、Android 与 iOS 桥。便携 Python 套件会发现 `mobile/tests` 和 `ios/Tests` 下的 pytest 模块。托管的 `full-validation` 还会校验 iOS 工程、Swift 语法树和临时线路信封。
- 桌面改动、主 CI 定义改动、夜间与手动全量检查都会执行 `desktop-smoke`。依次完成依赖审计、桌面测试、两种 macOS 架构的合成包检查和隔离 Electron 冒烟。
- 夜间和手动健康检查运行全部套件，不复用 PR 结果，不生成候选。夜间镜像安全审计沿用独立工作流。检索镜像与发布共用隔离构建目录和输入指纹，每次无缓存构建，不推送。应用镜像和检索镜像任务分别限时 30 和 60 分钟。
- 托管的浏览器检查分成五段（`browser-1` 至 `browser-5`），按 [lanes.json](../../tests/browser/lanes.json) 里实测的秒数配平。段数只写在工作流矩阵和 `ci_release_gate.BROWSER_PARTS` 两处，`test_ci_flow.py` 保证两者一致。
- 每个任务都有时间上限。单个浏览器测试超过五分钟会打印当时的调用栈并结束所在进程。托管浏览器按文件分配任务，`ci_suites.py` 仅给多进程浏览器任务加载调度插件。已超时的一项在 JUnit 中保留为错误，后续未执行项继续，整个任务仍失败。升级 pytest-xdist 后要复跑 `test_ci_suites.py` 的实际进程超时用例。

2026 年 12 月的失败记录和定向复验见[夜检跟进](nightly-followup.md)。

## 本机复验

预先安装 `requirements-ci.txt` 及下面的 iOS 测试依赖，准备与各自锁文件一致的前端和桌面 npm 依赖。检查脚本不会自行下载工具。首次运行前确认检出目录不含私人数据或用户配置。

一条命令跑完所有端：

```sh
python scripts/run_local_checks.py --tier full --freeze \
  --postgres-bin <pgsql/bin> --frontend-modules <node_modules> --electron <electron> --engines-root <旧浏览器目录>
```

- 互不依赖的检查同时进行，各自有独立进程和日志。浏览器最后运行并占满所有通道：先是 Chrome 全部用例，再由 Chromium 91（应用支持的最老安卓 WebView）和 WebKit 27.2（iOS、macOS Safari）重放与引擎有关的用例。
- `--freeze` 把当前文件（含未提交的改动）复制到临时目录后再测，测试期间可以继续改代码。
- `--lanes` 是同时进行的数量，默认最多五路。一路大约占用两个处理器核心，再多只会让每个用例变慢。
- 结果汇总在 `summary.md`：每项检查、每个浏览器一行，写出通过数和失败的用例名。缺少某个工具时该行写明缺什么，整体返回 2；有失败返回 1。

常用的局部检查：

```sh
python scripts/prepare_ci_runtime.py                                            # 新检出先准备合成夹具
python scripts/run_local_checks.py --tier pr --base HEAD --plan                 # 当前改动需要哪些检查
python scripts/run_local_checks.py --tier full --only frontend ios
python scripts/browser_lanes.py tests/browser/test_groups.py --engine chrome --engine chromium91 --engine webkit
python scripts/browser_lanes.py --failed <上次的输出目录>                        # 只重跑失败项
python scripts/browser_lanes.py --freeze --record                               # 全部通过后更新各模块的实测秒数
python -m pip install --require-hashes -r requirements-ios-test.txt
```

`--base HEAD` 只查看未提交的变更。检查整个分支时指定实际基线。`--only` 为定向补跑，报告不代表全套通过。

旧浏览器不会自动下载。`--engines-root`（或环境变量 `SNOW_TEST_ENGINES`）指向含 `wv91/`（Chromium 91 及其 Playwright 驱动）和 `wk210/`（Playwright 的 WebKit）的目录。新增依赖浏览器差异的界面时，把用例写进 `lanes.json` 的 `replay`（两个旧引擎都跑）或某个引擎的 `also`。

Windows 上将 `--postgres-bin` 指向已核验的 PostgreSQL 工具目录，使用 `python scripts/run_local_checks.py --tier full --only postgres --postgres-bin <目录>`。在本机临时数据库完成旧版→新版→旧版验证，并用独立临时实例验证备份恢复。保留完整 Git 历史，尤其是 0021、0022、0023 与图片回滚测试所引用的旧实现。只提供导出的源码目录无法运行这些兼容检查。

离线用例不能证明原生安装、Xcode 编译、签名、真机通知或商店审核结果。继续按[手机验收](../../mobile/PERSONAL.md)、[iOS 验收](ios-acceptance.md)和发布回执逐项核验。
