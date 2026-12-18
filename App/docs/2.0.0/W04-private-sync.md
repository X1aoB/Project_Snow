# 2.0.0 专属预览的记录同步、入口与数据库复核

基线为 #142 合并点 d0be15b9。以下结论来自本机源码、合成账号和独立临时服务。未读取线上配置或真实记录，未执行发布、外网探测、生产备份或密钥操作。

## 原有行为和本轮变动

- 注册时「自动同步聊天记录」默认勾选。已在账号关闭云记录的用户登录时不会被自动打开。空设备可以接入已经开启的账号，已有消息、群、手账或收藏时必须先确认。拒绝合并后会保留本机副本。可见入口是「我的 → 账号与记录 → 云端记录」。证据在 [登录流程](../../public_frontend/ui/login.js)、[设备空间](../../public_frontend/ui/account-space.js) 和 [记录适配器](../../public_frontend/ui/cloud.js)。
- #142 登录或首开由 [首页服务](../../public_frontend/ui/news.js) 安装同步任务。原任务在 350 毫秒后首次尝试，繁忙最多等待 5 秒，隐藏页面会清除唯一的定时器，输入中也可能错过。没有固定周期拉取。更改时只在本地预备数据，手动同步、退出登录、点击远程通知会另外触发。离开文档时仅非 BFCache 的 pagehide 尝试提交最多 10 个请求、共 56 KiB，不提前确认。参见 [MDN 对移动端 pagehide 可靠性的说明](https://developer.mozilla.org/en-US/docs/Web/API/Window/pagehide_event)。
- 本轮把中断的首开和未完成任务保留到前台可写、在线且交互空闲。输入、活动、弹窗、认证切换与未取得写锁时延后。消息、群及偏好变化合并到最后一次变化后 30 秒。普通 focus、online 和短切屏只唤醒已有任务。真正隐藏至少 60 秒再回来，或安卓发出 resume 或 permission 请求时，距上次成功至少 60 秒才补拉。手动按钮可以提前执行。网络瞬断重试间隔 5、20、60 秒，未成功则显示原因等待手动处理。无后台常驻轮询。时间依据为 [页面可见性事件](https://developer.mozilla.org/en-US/docs/Web/API/Document/visibilitychange_event) 和实际时钟。
- 同一窗口同时只执行一个同步。每次调用携带原会话前置条件。游标、清除代次、块幂等标识和冲突合并沿用 [原有算法](../../public_frontend/ui/cloud-sync.js)。先观察本机，核对清除代次，拉取后再提交差异。相同记录按版本和服务端顺序裁决，明确删除不会被旧版本复活，手账与指定偏好有合并规则。操作期间出现新编辑会保留待处理状态。拒绝、配额不足或副本更换后关闭页面也不自动重发被拒操作。授权变更、无法读取本机群记录、未合并的设备均不得声称已完成。
- 同步包含已落盘的单聊、已结算群聊、小聚、手账、选定的偏好与世界状态。设备上的草稿、未读、语音绑定、主动消息配置、API Key 和完整请求快照留在本机。群回合只增补经过格式检查的成员阵容，保留小聚参与者。额外签名提示只允许私聊角色的普通回复及见面消息，最多 768 个 ASCII 字符。群名称、其他轮次正文、私聊提示表和匿名结果不会加入群回合快照。服务端对签名和受众的验证属于聊天链。
- 安卓通知只在既有原生通道接收本会话确认过的水位。打开 tracking 可以重发该水位，本身不会发起拉取。常规网页事件只回传 phase 和整数 at。登录但关闭云记录时仍可提供原有设备作用域，云记录 enabled 保持关闭。原生通知不代表记录已写入，网页不会为同步发起付费模型或语音调用。桥的 app.js 与设备导航测试由主集成树接入。

## 本地证据和风险分级

|优先级|证据与影响|处置和剩余边界|
|---|---|---|
|高|上传期间关停重开云空间，旧版可能把旧密钥密文挂在新副本下。临时 PG 上的并发夹具先失败。|[SyncStore.push](../../backend/snow_app/chat_sync/store.py) 在锁内复核同一代次，不符返回原有 record_space_changed。已写入对象维持待回收，本机数据保留，用户确认后可再同步。混合部署期间旧进程仍可能绕过新检查，验收需核对所有上传写入者。|
|高|[边缘配置](../../infra/OriginEdge.Caddyfile) 原先对记录上传只允许 64 KiB，内层与已登录应用允许 2 MiB。[双层 Caddy 测试](../../tests/test_record_budget.py) 的 1,000,000 字节请求原为 413。|只对 records/push 统一上限。隔离代理接收端返回 204，普通请求 65,537 字节与记录上传 2,097,153 字节均被拒。应用继续检查来源、JSON、登录、分块读取超时及实际字节，记录正文另限 1,000,000 字节。|
|高|两个不同账号同时登记对象可能各自看到足够的全局余额。|[PG 并发测试](../../tests/test_sync_guards_postgres.py) 在 120 字节预算下并行登记两个 100 字节对象，只允许一笔。事务级建议锁只覆盖登记，不跨对象 I/O。依赖 PG 的 READ COMMITTED 新语句快照，旧写进程不参与该锁。|
|中|旧拉取只看压缩后大小，高压缩时响应可超过安卓单次读取上限。[合成回归](../../tests/test_sync_guards.py) 覆盖分块和清空事件。|按密文和规范化正文双重预算分页，分别限制块与清空事件数量。游标止于实际交付位置。12 个高压缩块加 3 个小块的实测中，响应峰值由 9,001,869 字节降至 750,578 字节，读回 15 条，页数从 1 增至 12。分页增加往返，正文预算不包括 JSON 外壳。|
|中|原先清空 64 个块需 69 条 SQL，事务越大锁定越久。|按相同账号及流批量标记对象，再删除并返还大小。相同测试只需 5 条 SQL，64 个对象全部待回收，事务失败仍回滚。|
|中|已开启同步的用户可能长期只见「等待同步」。|[手机与桌面回归](../../tests/browser/test_cloud_resume.py) 覆盖首开中断、延后、长短切屏、手动补同步、失败次数、跨设备读取及冲突不重发。设备未授权、离线或进程被系统杀死时不保证实时同步。|
|保留控制|登录身份、跨账号访问、私密字段与日志。|[账号路由](../../backend/snow_app/accounts/routes.py) 从会话取账号，禁用云记录要求近期确认。[记录路由](../../backend/snow_app/chat_sync/routes.py) 额外校验提供的会话前置条件，兼容旧客户端省略该头。推送、拉取和清除按主体限流。对象按账号独立加密，绑定账号、流和对象。日志使用 [字段白名单](../../backend/snow_app/public_logging.py)。账号间同块 ID、异空间清除、登录撤销、密钥轮换及日志裁剪有合成回归。|
|保留控制|最小权限、备份和恢复。|API、邮件角色及迁移所有者分离。应用连接池 5，额外连接 0，池等待和锁超时各 2 秒，语句超时 5 秒。[恢复演练](../../tests/postgres/test_cloud_snapshot.py) 以临时 PG 导入独立副本，检查关系、对象和认证解密。两个测试账号、4 个块、6 条记录可恢复，密钥缺失或备份校验不符拒绝。未验证实机 Restic、线上 ACL、生产数据量或灾备时长。|

PG 16.16 现有迁移头 20261216_0020，无新增表、字段、索引与角色授权。用 #142 和候选存储实现对同一个临时数据库执行旧写新读、新写旧读、再旧写新读，3 次均保留数据。另以单一合成账号共 8,207 块执行 7 次 EXPLAIN (ANALYZE, BUFFERS)。51 行增量查询使用 sync_block_pkey，计划行宽 163 降至 79 字节，均为 4 个共享缓存命中。按流定位 3 行使用 sync_block_stream_idx。全局容量统计仍顺序读取 94 页，单一账号占全部数据时分流统计读取 206 页，实测中位数分别约 0.84 与 2.31 毫秒。此为单机夹具，不能推算线上延迟。高并发时需留意聚合与全局登记锁的等待时间。

核查依据包括 [PG 多列索引](https://www.postgresql.org/docs/16/indexes-multicolumn.html)、[执行计划](https://www.postgresql.org/docs/16/using-explain.html)、[事务隔离](https://www.postgresql.org/docs/16/transaction-iso.html)、[建议锁](https://www.postgresql.org/docs/16/functions-admin.html)、[备份恢复](https://www.postgresql.org/docs/16/backup-dump.html)、OWASP 的[逐请求授权](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html)、[日志边界](https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html)与[请求预算](https://cheatsheetseries.owasp.org/cheatsheets/REST_Security_Cheat_Sheet.html)。

## 专属入口与变更门禁

1. 沿用 [专属授权策略](../../infra/owner-access.caddy)，访客访问官网与游戏仍为等待页，下载仍为 503。已有存活检查保持原状。授权后仅对 /official/、官网 30 个精确文件路径、/downloads/android/current.json 和 /downloads/android/Xiaoji-2.0.0-9.apk 提供 GET、HEAD。拒绝查询参数、路径别名、目录浏览、未列出的文件和其他安装包，不跳转，不转交应用兜底，不进入本地或 CDN 缓存。官网单独限制为同源脚本、样式、图片和请求。依据为 [Caddy 路由顺序](https://caddyserver.com/docs/caddyfile/directives/route)、[文件服务边界](https://caddyserver.com/docs/caddyfile/directives/file_server) 和 [请求体限制](https://caddyserver.com/docs/caddyfile/directives/request_body)。
2. [本地准备器](../../infra/private_preview.py) 仅用于回环验证，支持原有 15 项官网兼容子集及合成 Android 夹具。部署使用 [专属配置渲染器](../../ops/owner_access.py)，严禁使用回环模拟授权。核准实包还需提供独立的 APK、清单和签名证书摘要，并在安卓端通过签名及包身份核验。回环测试关闭管理接口、持久化与日志输出，临时独立上下文禁止外联。测试上游必须逐请求验证内部凭据。配置、浏览器状态及认证材料不得进入回执。
3. 受控上线前核验完整 30 项清单与各文件摘要，其中 Android 兼容子集 15 项每项均小于 4 MiB。官网、舞台及兼容子集必须来自同一获准批次。核对安卓签名验收记录、容量、完整备份、回退锚点、CI、公告与入口预算。独立审核网关策略和边缘限额的变更，不能以普通应用升版替换共享网关。原只读路由卷下 private/official 和 private/downloads/android 各自存放已审核的普通文件副本，禁止软链接、目录联接、机密或源码。按官方入口、游戏、访客、授权、错误响应缓存和错误主机逐项验收。
4. APK 独立推进。保留旧文件和原清单，在同一文件系统先核验并落定唯一版本文件，授权实读比对摘要，最后原子切换 current.json。回退时先恢复已验收清单，保留在途下载的文件。若无旧清单，恢复原先无更新入口的状态。安卓只接受更高版本，恢复清单不能替已安装客户端降级。官网按整份已验收资源回退，不能用源码目录作静态根。本轮没有执行以上线上步骤。

## 回归入口

- 专属网关使用独立 Caddy 可执行文件及临时端口。复核 `tests/test_private_routes.py`、`tests/test_private_preview.py`、`tests/test_record_budget.py`、`tests/test_owner_deployment.py` 和 `tests/test_owner_entry.py` 时，需确认 `SNOW_TEST_CADDY_BIN` 已指向本机测试工具且没有跳过。
- 浏览器组使用 [回环合成站点](../../tests/browser/site.py)。重点覆盖 `test_cloud_resume.py`、`test_cloud_minimum.py`、`test_device_navigation.py` 和 `test_sync_roundtrips.py`。配套桥接改动需在集成树同时存在。
- `tests/test_sync_guards_postgres.py`、`tests/test_accounts_sync_postgres.py` 与 `tests/test_postgres_integration.py` 只连接临时 PostgreSQL，旧版引用与仓库 CI 一致。恢复演练由 `tests/postgres/test_cloud_snapshot.py` 再启动独立库，并只使用测试新建的对象及密钥。

### 备份目录链接的独立复核

本机无已注册的隔离 Linux 实例，Windows 普通权限无法创建原测试要求的目录符号链接。`tests/test_ops_recovery.py` 的该项仍须在 Linux CI 复核，原用例和系统权限均未改变。

[独立回归](../../tests/test_backup_directory_links.py) 在临时目录中先确认普通记录目录会加入备份，再改用真实 NTFS 目录联接，核验重解析点类型和目标。沿用实际 `recovery_backup.backup` 及 `outside_database` 代码，断言在生成备份暂存目录、执行外部命令或写入转储前拒绝，并确认目标夹具原样保留。Windows 上独立用例通过，与原恢复组同跑为 19 项通过、原符号链接项 1 项跳过。此处覆盖路径重定向检查，Linux 权属、符号链接语义及真实归档系统仍须独立验证。
