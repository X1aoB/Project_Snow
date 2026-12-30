# 小吉终端 iOS 本机来信接口

手机每次发信都要提交本机保存的限时封套和这台设备的许可。服务器不会为这份许可排程，也不把封套或原始 Key 写入账号。手机没有获得运行机会时，这条路径不会生成来信。用户在前台确认一次后，许可持续到主动关闭、登录或封套到期、线路变化或其他资格失效。

## 开关与请求边界

账号功能打开时，`GET /public/v1/config` 的 `proactive_messages.letters.device` 提供 `enabled`、`notice_version` 和 `inbox_days`。版本为 `device-letter-cost-1`，收件箱保存 30 天。启用条件沿用账号、主动消息、场景动作和后台来信开关。托管生成进程的在线心跳不影响手机请求。账号已有有效托管后台授权时拒绝手机授权和生成。单独保存了托管线路的账号仍可选择本机封套。

以下接口统一使用 `POST /public/v2/letters/device/{action}`、`Content-Type: application/json`、与接口站点一致且在白名单内的 `Origin`、账号 Cookie、`X-Snow-Record-Session` 当前会话编号和 `X-Snow-Phone-Letters: 1`。成功响应为 HTTP 200 JSON，响应头含 `Cache-Control: no-store`。

- 所有请求包含 `installation_id`。该字段与 `request_id` 均为小写标准 UUIDv4。
- 线路字段为 `credential`、`provider`、`model`。封套必须属于当前登录主体，留存期可选 `2h`、`24h`、`3d`、`7d`、`30d`。拒绝账号托管句柄、订阅和临时标签页封套。中转地址仅从封套中读取。
- 带线路的请求必须同时带 `X-Snow-Time-Zone` 的 IANA 时区名和 `X-Snow-Quiet` 的 `HH:mm-HH:mm` 时段或 `off`。两个端点不能相同，允许跨夜。只使用服务器当前时间。请求中的聊天历史、角色、场景包、原始 Key、线路地址和其他未声明字段均会遭拒。

| action | 除安装编号外的字段 | 返回与操作 |
| --- | --- | --- |
| `challenge` | 线路字段 | `nonce`、`expires_ms`。挑战最多五分钟，新挑战会让同一安装的旧挑战失效 |
| `consent` | 线路字段、`nonce`、`notice_version`、`accepted_cost_notice`、`accepted_inbox_30d` | 仅在用户前台明确确认费用和留存后提交，两个确认值均须为布尔值 `true`。返回 `permit`、`expires_ms` |
| `clock` | 线路字段、`permit`，使用用户确认过的新时钟头 | 返回更新后的 `permit` 和原到期时间。重复同一目标可查回最近一次更新，较早的时钟许可不能继续生成 |
| `send` | 线路字段、`permit`、`request_id` | 唯一允许调用模型的入口，返回回执 |
| `receipt` | `request_id` | 只查同一账号、会话、安装和请求的回执。撤销许可后仍可查询，无需线路或时钟头 |
| `revoke` | 无 | 只撤销当前会话及安装的许可和未用挑战，返回 `{"enabled":false}` |

`expires_ms` 是本机封套和登录会话两者较早的到期时刻，单位为 Unix 毫秒。确认或更新时钟都不能延长有效期。挑战和许可是用途隔离的签名串，最长 1024 字符。确认结果不明时，先撤销当前安装的许可，再由用户决定是否重新确认。旧接口 `POST /public/v2/letters/background/revoke` 仍会停止整个账号的来信授权。

## 回执与费用

回执包含 `request_id`、`status`、`delivered`、`model_called`、`usage.provider_calls` 和 `wait_seconds`。调用标记表示请求是否已进入模型调用阶段，实际费用以服务商记录为准。等待秒数用于安排下一次独立发送机会。

| status | 调用标记与次数 | 含义 |
| --- | --- | --- |
| `completed` | `true`、1 | 已生成。只有同一事务写入且仍在有效收件箱中的信才会返回 `delivered: true` |
| `processing` | 均为 `null` | 当前执行者仍持有租约，只可查原回执 |
| `unknown` | `true`、1 或均为 `null` | 提交或执行结果不明，保留已用名额 |
| `failed` | `false`、0 或 `true`、1 | 已预留名额，可能在调用前终止，或调用后确定失败 |
| `missing` | 均为 `null` | 尚未看到这份请求的预留记录 |
| `skipped` | `false`、0 | 免打扰、限频或暂无合适角色和可用容量，本次未预留 |

发送响应丢失或结果不明时，只能用原编号查 `receipt`。即使第一次查询为 `missing`，也不能据此重发。服务器先查已有记录，再准备当天场景。账号内普通来信、托管后台和本机来信共享滚动两小时最多三次、至少间隔三十分钟和角色不重复的限制。失败、不确定和预留后被撤销的尝试均计入限额。预留、调用前和交付前都复核授权与免打扰状态。已发出的调用可能产生费用，即使在途撤销使来信未送达。

## 数据范围与兼容

- 生成使用当天系统状态，历史为空。账号收件箱只保留一份加密副本，沿用 `GET /public/v2/letters/inbox` 的游标和删除语义。收件箱内部请求编号由账号、会话、安装和原请求编号派生，手机按游标读取。此路径不会安排 APNs 推送。
- 现有 `public_verification` 中的专用标记只有摘要键、用途和时间。授权依赖的代次至少保留到许可到期。缺少标记时拒绝使用旧许可。标记中不含原始安装编号、封套或 Key。
- 单独的设备请求记录和无正文回执保留 31 天，覆盖最长 30 天封套及清理缓冲。记录复用 `public_proactive_attempt` 与 `public_request_cache`，包含摘要、公开角色编号、日期、执行状态和调用次数等元数据。账号密钥轮换不会改变查重键。普通聊天和普通来信的缓存期限保持原样。
- `public_credential_revocation` 只保留主体摘要、撤销截止时刻和过期时刻。新版本写入撤销时，保留期由 8 天改为 31 天，以覆盖 30 天封套。用户明确授权后，同一事务会将这条记录至少保留到许可到期。此前从未撤销过时，以 Unix 纪元作为占位截止时刻，不影响已签发的封套。旧版随后撤销时也会保留较长的到期时间。旧版已经清理的记录无法恢复。
- 无需新增表或迁移。合成回归见 `tests/test_device_letters.py` 与 `tests/test_device_letters_postgres.py`。后者在真实临时 PostgreSQL 上检查 API 角色权限、并发收费预留和 2.0 到 2.1 再回 2.0 的读写与清理行为。
