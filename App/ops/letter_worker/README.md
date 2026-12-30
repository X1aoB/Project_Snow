# 小吉终端 2.1 候选来信进程

此目录提供独立进程示例。仓库内的配置关闭调度和 Apple 推送。生产 Compose、现有部署命令、数据库和网络均不会随示例改变。

## 离线检查

在 `App` 下使用候选版本的 Python 3.12 环境。前两条命令不打开数据库、密钥文件、模型线路或推送连接。

```sh
python ops/letter_worker/launch.py --validate
python ops/letter_worker/launch.py
python -m pytest -q tests/test_letter_worker_candidate.py tests/test_letter_worker.py tests/test_notifications_apns.py tests/test_letter_inbox_cleanup.py
```

自动测试使用合成账号、临时存储、模拟模型和模拟 APNs。真实 PostgreSQL 回归用单独的临时测试库运行 `tests/test_background_letters_postgres.py`，禁止把 `TEST_POSTGRES_URL` 指向用户库。测试覆盖老版本读写、并发占位、跨日调度、丢失确认、撤权、收件清除和换绑。测试结果不构成候选验收或付费授权。

## 配置和启动

1. 让隔离候选库完成至 `20261226_0024` 的全部加法迁移。来信表始于 0021，0022 与 0023 分别加入海姆圈和世界圈，0024 加入推送登记许可。用与 API 相同的候选代码和锁定依赖，单独启动进程。镜像包含 `backend`。本目录的启动器和配置需从相同提交提供，可使用源码工作目录，或单独以只读方式提供在 `/app/ops/letter_worker` 下。
2. 将 `candidate.toml` 复制到仓库外的受限目录。填入候选数据库、只读数据版本目录、审核通过的线路标识列表、现有出口代理、状态签名密钥文件、账号密钥环文件、数据库密码文件。密钥文件由运行身份只读访问。进程使用 `project_snow_api` 行级读写权限，独立数据库连接池最多打开两个连接。无需数据库所有者口令、站点 TLS 私钥、客户端密钥或额外公网端口。
3. API 和 worker 使用相同的数据版本、状态密钥编号、账号主密钥及已启用线路集合。订阅连接器不参加后台任务。将外部副本顶层的 `enabled` 设为 `true` 后再做只读检查。启动器只传递列出的进程配置，禁用自动加载开发用 dotenv 文件，不继承模型密钥、完整数据库连接串或推送变量。
4. 用下列命令先校验配置，再检查数据库结构。第二条命令不发送模型请求、写入在线状态或发推送。核实隔离环境中没有真实付费许可、真实密钥及真实设备后，第三条命令可作为候选进程管理器的启动命令。持续运行会处理已授权的到期任务。

```sh
python ops/letter_worker/launch.py --config /run/project-snow-candidate/worker.toml --validate
python ops/letter_worker/launch.py --config /run/project-snow-candidate/worker.toml --check
python ops/letter_worker/launch.py --config /run/project-snow-candidate/worker.toml
```

模块入口为 `python -m backend.snow_app.accounts.letter_worker`。启动器与模块均接受 `--once`，会实际处理至多一个到期许可和至多 64 个待发通知，可能产生费用。该选项不宣告常驻服务在线。候选默认不执行此选项。

启动器在 Windows 等待子进程并返回其退出码，在 POSIX 原位接管进程。启用后 `--check` 仅验证数据库连接和表读取权限。启动常驻调度另需能通过校验的完整数据版本目录。随仓库提交的默认关闭配置只做解析，返回成功无法证明数据库或调度可用。独立回归 `tests/test_candidate_worker_postgres.py` 在专用本机临时 PostgreSQL 集群建立一次性数据库，配置测试角色并运行真实启动器。它使用合成数据包、空许可和空推送队列，核对 2.0 旧代码读写、旧结构拒绝、0023 缺推送登记许可时拒绝、0024 检查和空跑、在线心跳以及旧代码回读。该测试需要建库和配置测试角色权限，只能交给可销毁的测试集群。

API 还需显式设置 `PUBLIC_BACKGROUND_LETTERS_ENABLED=true`，并开启既有账号、场景和主动消息功能。静态配置 `proactive_messages.letters.background.enabled` 只表示 API 接受后台功能。常驻进程每 15 秒写一次与配置和密钥环绑定的存活标记，45 秒未刷新后，状态接口返回 `worker_available=false` 并拒绝新许可。停服时继续提供收件、清除和撤销。已有许可仍受账号、会话、线路和各项撤权检查约束。单独关闭网页入口不会停止已经运行的独立进程。

## 协议和费用边界

全部路径相对于 `/public/v2`。同源会话 Cookie 和 `X-Snow-Record-Session` 必须属于同一次登录。写请求带合法同源 Origin 和 JSON 请求体。账号每次切换都丢弃旧会话的在途响应。

- `GET /letters/background` 还要求 `X-Snow-Phone-Letters: 1`、IANA 时区 `X-Snow-Time-Zone`，以及可选的 `X-Snow-Quiet`，例如 `22:00-07:00`。返回 `enabled`、`worker_available`、`nonce`。已开启时还返回 `provider`、`model`、`expires_ms`、`zone`、`quiet`。读取不会续期或改动静默偏好。
- 首次开启需要用户确认现有托管线路和模型可能产生的费用。`POST /letters/background` 使用同一组头及 `provider`、`model`、`reasoning_effort=null`、账号线路句柄 `credential`、五分钟内的一次性 `nonce`、`notice_version=background-letter-cost-1` 和 `accepted_cost_notice=true`。结果不明确时只查状态。设备本地密钥不能作为后台线路。该许可仅用于角色来信。
- 支持版本核对的客户端在读取和开启许可时传 `X-Snow-Letter-Clock: 1`。开启状态额外带有 `clock_scope` 和 `clock_revision`。调整时区或静默时段用 `POST /letters/background/clock`，提交原 `clock_scope`、以原 `clock_revision` 为值的 `expected_revision` 及最新时区和静默头，仅修改已有许可。作用域改变或不同设备已先改为另一时段时返回 409，重新读状态后由玩家决定。相同许可上相同目标时段可幂等核对。带版本头但提交空对象返回 422。旧端不带头的空对象仍受支持。`POST /letters/background/revoke` 提交空对象并保留手机来信头，无需时区。同账号其他端可撤销。原登录结束、线路过期、更换模型或线路、撤回托管、关闭来信、注销账号和上游拒绝凭据均阻止旧授权继续使用。重新开启必须重新确认。
- 2.0 的 `/letters/hosted` 固定两小时或更短的许可保持原时限。它不能创建 2.1 的长期任务。两种客户端和服务器使用同一账号的滚动两小时上限三次、同角色不重复、至少间隔三十分钟。跨日不会刷新额度。失败和不确定请求计入次数。模型请求进入网络后只做结果核对。
- `GET /letters/inbox?after=0` 每次最多返回 50 条，含 `items`、`more` 和 `high_watermark`。按账号在本地去重 `event_id`、`message_id`，持久化成功后按最后一条的 `seq` 前进。不能跳到尚未读完的高水位。新设备从 0 开始，每台设备分别补收。
- `POST /letters/inbox/clear` 可提交 `{"scope":"all","through":123}`，或提交 `scope=thread`、`character_id` 及 `through`。传入已读取的序号或清除前读取的高水位可保护后到的新信。省略时清除到事务开始处理时的最新位置。返回 `removed` 和 `through`。按角色清除不能跳过其他角色的本地游标。清除不会取消许可，也不会返还已占用次数。

## 本机线路与账号托管分开核对

本机密钥只随当前授权的同源请求使用。两种手机实现都要求真实登录与可恢复的有效线路，许可截止时间取二者中较早的时间。切换账号、结束登录、改线、换型号和主动撤销后重新开启都需再次确认费用。临时标签页与订阅配对不具备这种能力。系统通知权限不授予付费权限，关闭通知也不等于关闭来信。服务端对所有通道共用账号次数和间隔。后台任务不附带试穿或当前衣橱字段。

- 安卓本机使用 `POST /letters/device/android/challenge`，将每次申请的新 UUIDv4、供应方、型号与留存线路封装绑定到本次确认。五分钟内确认后用相同编号作为 `model_session_id`，向 `POST /rendezvous/consent` 提交 `local_nonce`、`phone-local-cost-1`、原留存期限和明确费用同意。该许可仅可用于 `POST /letters`，从本机选取该角色至多六条完整消息，保留原请求号和本地会话。角色来信保存到本机会话。关闭或确认结果不明时，先停用本机计划，使用原编号通过 `POST /letters/device/android/revoke` 核销，断网时只保留授权所属摘要、编号和截止时间。已发送的请求只能按原号查回。2.0 既有手机和前台许可路径继续按各自原期限处理。
- iOS 本机由系统决定是否提供后台执行机会。按 `/letters/device/` 下的 `challenge`、`consent`、`clock`、`send`、`receipt`、`revoke` 六个 POST 操作核验。确认包括来信费用和在账号收件箱中最多留存 30 天。发送不读取本机对话历史，未确认的投递按原号查回。系统允许时显示本地提醒。切勿将本机唤醒记作账号服务端调度或 APNs 送达。
- 本机授权依赖的无正文撤销标记须覆盖最长留存线路，保留窗口可达 31 天。它不包含模型密钥。验证原始设备、其他设备、账号调度和前台同时申请时只有符合频率与当前授权的一方能进入模型调用。检查旧端撤回之后切回新版，也要检查同一设备关闭后重新打开和跨午夜的情况。

## 通知与隐私

推送独立于费用许可。用户允许系统通知后才注册设备。`POST /notifications/apns/register` 接受随机小写 UUIDv4 的 `installation_id`、`environment` 为 `sandbox` 或 `production`，以及偶数长度 2 至 512 的小写十六进制 `device_token`。撤销接口 `POST /notifications/apns/revoke` 只需同一安装编号。两者均幂等返回 204。换绑会清除上一绑定的待发通知，退出登录会级联注销设备。

只有需要候选 Apple 集成时才单独配置 `[apns]`。对应变量为 `PUBLIC_APNS_TEAM_ID`、`PUBLIC_APNS_KEY_ID`、`PUBLIC_APNS_TOPIC` 和 `PUBLIC_APNS_PRIVATE_KEY_FILE`。配置缺失或无效时不排队和发送。进程按 [Apple 的令牌认证要求](https://developer.apple.com/documentation/usernotifications/establishing-a-token-based-connection-to-apns) 使用 ES256 短期令牌，按 [APNs 请求规范](https://developer.apple.com/documentation/usernotifications/sending-notification-requests-to-apns) 使用 HTTP/2。提醒仅包含通用文案和随机 `event_id`，不发送原文、角色、账号或模型信息。派发前复核会话、绑定、许可和静默时段。超时或未知响应不补发。设备端点击后通过 `GET /notifications/events/{event_id}` 换取 `event_id`、`kind=thread` 和角色 `room`，无权、已删除或过期时回到列表。

收件正文和设备凭据分别用现有账号密钥环加密，支持现有密钥轮换流程。收件保留最多 30 天供补收，过期后读取接口立即过滤，账号维护任务清理过期行。账号注销冷静期内不可读取，注销开始时撤销许可和设备注册，最终删除账号时级联删除收件及高水位。普通请求缓存只保留后台尝试的结果元数据。

云记录与收件各自工作。当账号详情具备 `records.chat_only_disable=true` 时，新版关闭云记录会把当前 `records.timeline` 和 `scope=chat` 一起交给 `POST /records/disable`。该请求须携带同一会话的 `X-Snow-Record-Session` 并确认身份。服务器删除这一代聊天云副本，保留收件箱和待发通知。其他设备已重新开启云记录时，旧请求返回 409，须重新核对，不能自动降级。旧版的空对象请求在删除已有云空间时仍会连同账号收件和未发通知一起清除。

删除同步中的某条来信和清空单聊仍在同一事务中删除相应收件副本及未发通知。检测到 `records.letter_clear_through=true` 后，清空 `thread:*` 需提交原会话头、`expected_epoch`、非空原云记录 `cursor` 和清空开始时已收到的 `letter_through`。未收或旧队列没有该进度时用 0。页面退出时和重试时复用持久化的原值。遇到新云空间或超出当前收件范围的进度，服务器拒绝该次操作。旧客户端不带此字段时，仍按提交时该角色的全部入箱信件处理。仅暂停本地同步不会删除服务器副本。各设备本地记录会保留，重新开启同步后可能再上传。云记录关闭时，可以显式调用收件清除接口。后续新来信仍由独立费用许可控制。

## 停止、回退与备份

先关闭 API 新增许可入口并停止候选进程管理器的自动拉起。只向本候选 worker 发终止信号。支持 POSIX 信号的常驻进程会停止领取新任务，等待当前请求在总超时内收尾。进程管理器宜留出至少 150 秒。等待存活标记失效，并核对在途任务和通知。若被强制中断，45 秒租约到期后由恢复中的 worker 把遗留尝试归入未知结果。不能重放曾经可能收费的任务。

应用回退使用已验收的旧程序，保留加法表和计次记录。2.0 不执行后台任务。重新启用前核对原登录、托管线路、静默时段和已经撤销的权限。旧版运行期间没有 2.1 的收件清理钩子，重新开放补收前需核对旧版发生的云端删除。

数据库备份可能包含加密收件、设备绑定、许可和计费记录。仅备份云端对象无法重建它们。按既有受控备份与密钥轮换流程保管，切勿将密钥或原始行写入日志。恢复演练只用隔离目标，禁止启动 worker、开放新授权或装入推送凭据。较旧备份无法证明备份后的退出、撤权、删除或新计费尝试。正式恢复另行评审，并先与更新的授权、删除和计费记录核对。无法核实的旧许可与设备绑定保持停用，重新取得用户确认前不得恢复派发。旧收件副本在核实删除范围前不得对用户开放。此示例不包含生产恢复或部署操作。
