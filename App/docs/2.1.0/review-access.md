# 世界圈审核权限与私有审核台

> 本页保留旧版配对流程。2.1.0 双圈直发请看[双圈直发与站长管理](circles-direct-1229.md)。在任账号和独立授权继续复用，页面直接验证身份，无需配对服务、词表或举报邮件。

2026-12-29 · 本地候选 · 尚未对任何正式账号授权。所有界面、数据库和并发结果均来自合成账号。正式站点、密钥、管理员席位和邮件收件人保持原状。

## 入口与使用

1. 仅当账号服务、世界圈和独立审核都启用，且当前登录人是获单独授权的在任管理员，手机「我的」才有「审核中心」，电脑「账号与记录」才有「打开审核中心」。从 [pages.js](../../public_frontend/ui/pages.js) 或 [account.js](../../public_frontend/ui/account.js) 按需加载 [review.js](../../public_frontend/ui/review.js) 的 `openReview(host)`。普通账号、仅有管理员身份、待注销或已转任的账号均不可用。
2. 先在可信电脑通过回环入口打开 `/admin/v1/world/console`，再在「审核中心」用当前账号重新验证。可用受支持的密码、邮箱验证码或通行密钥。恢复流程不能替代本次验证。把一次性凭证直接填入自己的审核台，不发给他人、不截图、不放进网址。跨设备操作要留意剪贴板同步。
3. 领取后 120 秒内仅可兑换一次。自重新验证开始至多 10 分钟，原登录更早过期时随之终止。页面同时核对本机时间和单调时钟，服务端独立检查时限。重新领取会作废此前凭证及已打开的审核台。关闭提示框会清掉显示，主动撤销用「锁定审核台」。账号页收到失权或换号通知时，同步擦除未提交的密码、验证码和已签发凭证，移除凭证框并放弃迟到的验证响应，不等待浏览器派发弹窗关闭事件。管理端撤权到页面获知之间仍有网络延迟，服务端独立拒绝旧凭证。审核结束用私有台退出。网络中断时在账号端锁定并核对结果。
4. 账号端沿用通用弹窗和 `.stack`、`.fine`、`.field`、`.note[role=status]`、`.btn.primary`。状态包括待验证、验证中、验证失败、待兑换、到期、锁定中、锁定结果不明、已锁定和换号。弹窗只产生临时凭证，案件和处置留在私有台。案件结构和处置表见[世界圈](world-circle.md)。

## 身份与边界

| 环节 | 行为 |
| --- | --- |
| 配置 | `PUBLIC_WORLD_REVIEW_V1` 默认为关。公开配置 `world_circle.review_enabled` 指示功能开关，不披露人员。符合资格时 `GET /public/v2/account` 多出 `world_review.available=true`，其他账号省略。 |
| 领取 | `POST /public/v2/account/review-unlock` 要求同源、当前登录、唯一且匹配的 `X-Snow-Record-Session`、原登录参数与 `confirm=true`。沿用登录限流及二次验证，成功返回 `ticket` 和 `valid_ms`。验证临时会话会被消耗，不延长其他账号操作的确认窗口。 |
| 锁定 | `POST /public/v2/account/review-lock` 提交空对象并校验同一账号条件。完成后 `closed=true`，该授权下待用和使用中的凭证均失效。换号返回 409 `record_session_changed`，无权返回 403 `review_unavailable`，缺少确认或身份不符为 403 `confirmation_required`、`confirmation_mismatch`，登录过期为 401 `session_expired`。不接受查询参数或恢复专用请求。 |
| 兑换 | 仅私有服务接受 `POST /admin/v1/world/exchange`，空对象和单个 `Authorization` 头，认证方案为 `SnowPair`。响应中的 `key` 和 `valid_ms` 仅在当前页面内使用。 |
| 办案 | 私有前缀下的 `/cases`、`/reports`、`/decide`、`/status` 和 `/leave` 都是 POST，方案为 `SnowReview`。每次查验在任身份、授权、会话和时限。状态检查不会续期。前台每 15 秒复查，后台隐藏列表，恢复后重新核验。私有请求 12 秒无结果会中止，权限检查无法确认时清空案件，处置结果未确认时只提示查证。锁定令牌的服务端校验逐次执行，页面清空有网络与轮询延迟。退出或离开页面后清理本地内容。拒绝越权或无效认证为 403，输入错误为 422，存储暂不可用为 503。 |
| 储存 | [0029](../../migrations/versions/20261229_0029_world_review.py) 添加 `acct_world_reviewer` 和 `acct_world_review_access`。前者绑定现任席位、账号和任职时间，后者每次授权最多一条，仅存凭证摘要。登录或授权删除联动失效。换任清除旧授权，即使同毫秒换回也要重授。加密的处置记录附带审核人代号，公开回执无该字段。 |
| 发言 | 正式环境下，私有词表及预先核定的摘要有效、审核功能已启用且存在有效在任授权，才接收新昵称、发帖和评论。缺条件时统一 `filter_ready=false` 和 503 `world_filter_unavailable`。不得泄露具体缺项、命中词、管理员身份。历史回执、举报、删除和申诉保留独立处理路径。 |

审核台仅接受回环主机，浏览器请求校验来源，禁缓存、禁嵌入，不把认证材料写入地址、Cookie 或 Web Storage。禁止记录凭证、正文、审核说明和账号标识。单独的反馈令牌不能用于正式审核。设计参考 [OWASP 逐请求授权](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html#validate-the-permissions-on-every-request)和[绝对过期](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html#absolute-timeout)。

## 后续获批后的操作顺序

1. 先在隔离库回放旧版、新版和旧版，验证备份恢复和兼容性。正式候选需已迁移至 0029，先处理[旧帖保护](legacy-heim.md)。世界圈保持关闭，检查在任管理员的归属，不能按昵称、截图或聊天线程猜测身份。
2. [私有服务示例](../../ops/world_review/compose.review.yml) 是与 `compose.prod.yml` 组合的可选配置，profile 为 `world-review`。默认发布流程不启用它。单独核验不可变镜像、主机回环端口、现有内部网络、密钥挂载和资源。使用 [private:create](../../backend/snow_app/world_circle/private.py) 自检数据库角色，限制为 `project_snow_api`，不得有任命权限。仅挂入该角色密码与同一账号密钥环的只读文件，禁用代理头和访问日志。不需要反馈令牌、数据库所有者连接串、词表、SMTP 或模型密钥。不要给现有反馈管理进程补挂账号密钥，不为审核台增设公网路由。
3. 在获批的私有交互终端、使用库所有者权限和对应账号密钥的短期环境中，从 App 目录运行下面的 [命令](../../backend/snow_app/world_circle/appoint.py)。只在隐藏提示中键入已核实的现任管理员邮箱。先 `check`。授权或撤销均需单独输入动作名确认，完成后再 `check` 核实。重复授予同一任职期不重建授权。无权、人员不符或结果未确认均先复核。工具不会改变管理席位。

```text
python -B -m backend.snow_app.world_circle.appoint check
python -B -m backend.snow_app.world_circle.appoint grant
python -B -m backend.snow_app.world_circle.appoint revoke
```

4. 依[上线条件清单](activation-readiness.md)分别核对 API、私有审核、邮件和可选海姆进程。API 需要账号、世界圈和审核三开关，词表用 `PUBLIC_WORLD_FILTER_PATH` 和 `PUBLIC_WORLD_FILTER_SHA256` 绑定获批文件。禁止把词表放在网页包、日志、镜像或公开文档里。有效的授权记录无法证明有人员值守，须在开放前验证私有台可用、提醒送达、申诉和人员交接。若审批或任一实测缺失，保持关闭。
5. 停用时先关新发言，清点待处理举报及申诉，保留可用申诉渠道。锁定审核台，必要时使用 `revoke`，再按批准的方案关闭开关和私有进程。保留扩展表、加密历史、过期记录、回执和恢复材料。旧版回退须保持世界圈关闭。

## 本机合成演示

在 App 的开发环境交互终端运行 `python -B -m scripts.preview_circles --reviewer`，按隐藏提示给临时账号设置本次专用密码。只使用演示资料。分别打开两个回环地址，在玩家页面选择「审核中心」后用「邮箱密码」重新验证，按本页步骤打开私有审核台、锁定并刷新。此模式不预填管理令牌，不开放切换模拟账号和拨时钟。按 Ctrl+C 停止，临时数据库随进程正常退出清除。

## 复验范围

- [账号与接口](../../tests/test_world_review_access.py)和[真实 PostgreSQL 合成账号](../../tests/test_world_review_postgres.py)验证资格、跨号、换任、撤销、过期、同时兑换和办案。另用[进程配置回归](../../tests/test_world_review_private.py)检查角色权限、隔离入口和配置模板。
- [手机与桌面回放](../../tests/browser/test_review_access.py)验证入口、重新验证、私有台和锁定。[双回环端口演示](../../tests/browser/test_preview_circles.py)覆盖手机重验、审核台清空和演示控制隔离。浏览器仅使用合成内容。本机普通圈子预览的旧令牌只用于隔离演示，不能据此判定正式资格。
- 本轮没有启动生产服务、操作真实账号、实发邮件或测试正式网络。Docker 组合启动、回环转接、真实管理员核验、恢复演练和上线决定仍需独立回执。
