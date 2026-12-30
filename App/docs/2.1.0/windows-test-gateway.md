# Windows 64 位未签名测试版的独立下载入口

唯一允许的测试文件路径为 `/downloads/desktop/test/Xiaoji-2.1.0-win32-x64-unsigned.exe`。
默认的 2.1.0 网关拒绝此路径，官网只显示准备进度。测试版没有发布者数字签名，
只用于隔离测试，不加入桌面更新清单。Windows 正式安装包的签名要求、macOS 的签名
及公证要求、Android 的签名和更新清单都保持原样。

## 离线核对与生成

保留[原生构建和复验](../../client/README.md)的安装器、原始 `tools/verify-win.cjs`
JSON 回执和独立锁文件。先按原流程运行 `tools/check-payload.cjs`，核对来源提交、
内容、锁和启动记录。安装器的 SHA-256、字节数及回执自身的 SHA-256 采用独立确认的值。
测试回执和锁文件放在站点之外。不得把调试包、其他构建或签名包改名替换。

在应用目录下，经授权的本地准备程序可使用以下接口。凭据仅在受保护的进程内传给
渲染器，不写入命令行、日志、验收报告或 Git。

```python
from ops.release_access import Audience, render
from ops.windows_test_210 import verify_windows_test_210

pin = verify_windows_test_210(
    installer_path, native_receipt_path,
    sha256=reviewed_sha256, size=reviewed_bytes, receipt_sha256=reviewed_receipt_sha256,
)
files = render(
    infra, sticker, secret, audience=Audience.RESTRICTED,
    formal=True, installers_210=True, windows_test_210=pin,
)
```

两个文件路径均为 `pathlib.Path`，摘要为 64 位小写十六进制，大小为正整数。
函数只读文件，检查安装器证书表为空，并从与其摘要匹配的原生回执核对应用版本、
平台、架构、未签名状态和离线启动结果。该检查不会启动程序，也不证明发布者身份。
策略生成只返回内存中的文件，不激活服务。公开候选需单独选择 `Audience.PUBLIC`
并执行正常的人工验收流程。

## 暂存、核验与撤回

只将经核准的普通文件副本放在只读路由卷的 `private/downloads/desktop/test/` 下。
在核对封存策略时，`smoke_audience.selected` 会重新读取该文件并核验实际大小、
SHA-256 和证书表。网关仅接受精确路径的 GET 与 HEAD，禁止查询参数、目录别名、
分段响应和共享缓存。仅在 200 响应且大小与封存值一致时返回
`X-Snow-Windows-Test`，其值为 `2.1.0 win32-x64 unsigned <字节数> <SHA-256>`。

用户点选 Windows 后，官网核对 HEAD 响应并展示未签名风险、大小和摘要。用户确认
后才显示下载链接。直链本身遵循所选网关的访客权限。浏览器直接保存文件，网关
不会每次下载都重算摘要。验收时必须另行核对整包下载内容，文件变更要重新验收。

撤回时恢复先前已验收的整套策略，或在复建原 2.1.0 策略时省略
`windows_test_210`。确认测试路径返回 404、官网恢复进度提示，正式分发和回滚
文件保持不变。不要只移除仍被已启用策略引用的文件。
