# 数据包、发布开关与公告交接

已按要求先 fetch，再从 `origin/main` 的 `625df63f40d3622864f43323cd0fa9e6f72aff9a` 建立分支 `codex/snow-1.4.1`。开工前已读取 GPT待办.md，本包未发现未关闭的 R141 编号。数据包构建和实际服务器验收分别留有门槛。

## 本机证据

- `runtime/release-1.4.1/package/public-inputs.json` 记录父包的 2,774 条署名。输入检查逐文件核验父包摘要，检查所有活动文档的来源，逐行重建物理位置和在既有块中的偏移，并将两表涉及的 132 个 wiki 页面关联到已有署名。
- `runtime/release-1.4.1/package/reader-parent.json` 来自真实 1.4.0 父包。旧引擎源自精确基点。两个应用均能加载父包、得到相同的 8,799 个文档 ID、FTS 结果和 `2026.08.19.1` 服务索引。合成父/子包的旧新旧读回由 test_story_data_release.py 另行覆盖。
- 两个公开附表的 SHA-256 分别为 `2fa6adb3f616d10c447c46b41f7e7bdbeeb0b59b18274032493e6ec10a3f998f`（标注）及 `40c890d43b7e2c5698f958c487bef9a716429a4422dfd713bb59f72f43a8f25a`（固定行）。通用构建器和 1.4.1 专用构建器都检查固定的 wiki 行。
- `runtime/release-1.4.1/package/flags-check.json` 记录锁定的 23 个候选开关及模板摘要。模板与 1.4.0 生产记录的原 21 项逐键一致，新加的排序与标注均为 true。
- 公告内容检查在 `runtime/release-1.4.1/package/announcement-preview.json`，相对基点新增的有效 ID 为 `2026-12-01-snow-1-4-1`。正式的 committed-feed 报告以当时线上及候选的完整 SHA 重做，随后核对页面和 HTTP 缓存策略。
- 首次容量读数保存在 `runtime/release-1.4.1/package/capacity.json`。12 月 2 日清理后重试，可用空间从 30.2 GiB 增至 93.1 GiB，使用率为 89.95%。容量脚本和正式构建器均在写包前拒绝该输出卷。复测数值与构建日志分别见同目录 `capacity-retry-20261202-081658.json` 和 `build-retry-20261202-081658.log`。这是小B给出本机比例例外之前的历史记录。
- 以隔离的合成环境运行本次受影响的服务、索引、身份卡、公告与部署测试。首轮 399 项通过，9 项跳过，745 个子测通过，两项失败，见 `runtime/release-1.4.1/package/integration.xml`。其中部署用例在 Git Bash 使用已验官方摘要的 jq 后重跑通过，6 个允许场景、6 个拒绝场景均通过，见同目录 `stale-probe.xml`。当时另一项失败是数据版本断言拦住仍指向父包的发行清单。单独重跑候选回执和数据包测试，93 项通过，1 项在 Windows 跳过。未连接实际服务器。
- PR 的 data 作业已加入五个新增的合成测试模块，并从固定提交单独提取旧读取器，覆盖旧版读取合成的新包再回退。实际 GitHub CI 要在签名推送后运行。

## 12 月 2 日本机构建与读回

小B授权 `2026.12.01.1` 的本机打包使用 `--allow-high-used-ratio`。构建、恢复绑定和写指针前都保留 12 GiB 下限。构建前实测可用 87.6425 GiB，作业限制为 8 个逻辑处理器和 8 GiB 内存。详见 `runtime/release-1.4.1/package/local-build-1202.json`。

正式包位于 `App/runtime/releases/2026.12.01.1`。大小 297,948,662 字节，manifest 的 SHA-256 为 `fc29b289e717ce767745d2496d3d7a8dbef726c01a132b74b23fd34e11ba460d`。实际生成的摘要已写入发行指针。两版校验器通过，两个读取器完成真实父、新、父读回。文件与标注差异见 `runtime/release-1.4.1/package/payload-1202.json`，六次读取记录见同目录 `reader-old-new-old.json`。线上的新服务索引与原有可回退索引需在 stage 时分别核验。

本次固定版本后的集成 JUnit、容量边界与开发集真实包回归见[本机发布验证](../release-1.4.1-validation.md#本机构建后的回归证据)。代码与数据变更的签名计划保存在本机 `App/runtime/release-1.4.1/pre-sign/signing-plan.json`。

## 12 月 3 日生产交接

小B批准具体候选后，蓝色生产切到 `a75b14340637808919795238b31ea90030521929`，数据为 `2026.12.01.1`。上传、暂存和晋级三次均通过服务器容量检查。现场核对了新服务索引、旧锚点、正式开关、三道回忆题、公开公告及上线后十分钟的监控。逐项结果、限制与证据文件列于[生产验收](../release-1.4.1-validation.md#候选验收与生产晋级)。
