# 隔离来信验证

本目录只生成独立测试工程和合成数据，禁止用于产品打包。设备夹具使用测试证书、`testOnly` 和独立包名，移除联网与安装包权限。测试加载的网页、账号、时钟调整和模型响应都在本地。不要导入真实浏览器配置、Cookie、消息或任何密钥。

## 准备受控网页

在仓库根目录使用项目测试 Python 环境。需要本地已有的目标提交、构建目录、测试依赖和隔离浏览器。下例的 `$lab` 是新建的临时目录，`$ui` 指向经摘要核实的 H10 构建根，包含 `public_frontend`。每次运行使用新的输出路径。

```powershell
$tool = "App/mobile/tests/offline_device"
$revision = "00b14ed336e6a7449b142e719e3bcb8c6cd5fe2c"
$entry = "d5b4db52fe7918f416e93476f304d08c5368dbad82e1ae5df4d33e88dfa7deef"
& $python -I -B -X utf8 "$tool/seed.py" $revision $chrome "$lab/hosted" --hosted
& $python -I -B -X utf8 "$tool/webview.py" "$lab/device" $ui "$lab/hosted" $entry
$assets = "$lab/device/app/src/release/assets"
& $python -I -B -X utf8 "$tool/page_probe.py" $assets $chrome chromium hosted two handoff hold tap twice h10 read
& $python -I -B -X utf8 "$tool/page_probe.py" $assets $webkit webkit loopback hosted two handoff hold tap twice h10 read
```

Chromium 在断网模式拦截同域请求，不解析外域。WebKit 用独立的数字回环来源，仅在测试内存中映射域名。两者都阻止服务工作线程及未识别请求。仅 `redirect` 场景的 WebKit 用独立短时回环 HTTP 服务返回无正文 307，拒绝带参数、授权或请求体的访问。

把上例 `hosted` 以后的参数分别替换为下列组合。每次均从新建的浏览器上下文开始。

| 参数 | 期望行为 |
| --- | --- |
| `two handoff hold tap twice reenter h10 read` | 等待写入期间再次切出，旧等待取消。重进后只有一次交付，三段可见，出现已读回执。 |
| `two handoff tap twice h10 read peer` | 第二个应用页面持锁，八秒后出现恢复提示，关闭持有页后继续打开会话。 |
| `two handoff tap h10 read peer takeover` | 选择在这里继续时取消旧跳转，重新点击后才进入会话。 |
| `six handoff delayed read` | 未点击时三段未读，点击后清零。 |
| `two handoff expired` | 已过期时拒绝后台调用。 |
| `revoke`、`redirect`、`invalid-zone` | 分别验证停止授权、拒绝跳转和无法识别本机时区。 |

## Android 系统试验

只在新建的隔离系统中测试。设备由负责隔离设备的人员操作。用独立的 Android 测试用户目录和调试签名，在上例导出工程中执行 `gradlew.bat --offline --max-workers=1 -PpersonalRelease=true :app:assembleRelease`。先核对包名 `com.projectsnow.mobile.a05web`、测试标记、权限和业务资源摘要。生产工程和正式证书不得用于此流程。

- 账号托管从首页「通讯线路」选择「允许 2 小时」。分别验证取消和确认，并在原生设置单独同意通知与后台收件。本机档使用新的 `seed.py` 输出，省略 `--hosted`，在生成时就已取得合成短时许可。更换合成账号使用全新的隔离测试档。重新载入不会续期，也不会为已完成的合成请求生成第二条消息。
- 第一次保存的计划距到期 12 分钟。可用测试按钮在到期前将同一个请求改成 120 秒或 6 分钟。可选「回复延迟85秒」和「归还时持锁 10 秒」。切到其他应用或锁屏后记录主页面释放、独立页落库、系统卡片和点击回到原会话的顺序。仅状态栏常驻、到时提示或返回应用后才落库都不满足实际后台收件。
- 慢启动对照在 `webview.py` 中增加 `--delay-start`，另存新目录。仅对前台页面保留真实 DOM 判定结果至第 32 秒，延迟合成 HTML 中的模块导入至第 36 秒。观察第 30 秒提示，保持不点击，核对同一文档自行恢复。主体模块、原生业务判断、用户存储和系统时间保持不变。
- 不需要网页业务时，`prepare.py <新目录>` 可导出简化的 `com.projectsnow.mobile.a05qa` 夹具，单独检查调度、连续两轮、真实 IndexedDB 事务和通知卡。它使用合成页面，不代表正式网页。
- 验证用户停止时，分别用隔离系统的强行停止和任务管理器停止。核对进程、作业、状态卡、提交次数和重开原因。即使系统继续调用原作业，也不应再提交请求。重新授权后，在新计划到期前选「退到后台后模拟进程回收」并切出。只有专用离线测试包在交出写锁、任务仍有效且未回前台时才会结束自身进程。此项用于验证重新启动后的恢复，不能替代真实低内存回收。日志只记授权判定类别，忽略未能关联到当前进程的标识。

报告只取阶段、数量、相对时间和脱敏断言。浏览器脚本层的通过不能证明系统调度，模拟设备结果也不能证明具体零售手机的厂商行为。
