# 世界圈接口与审核

世界圈是登录玩家之间的文字论坛，只按新帖先后排序。没有角色、好友分组、私信、推荐、图片、附件、模型调用或费用。海姆圈只属于当前账号及其角色。两个圈的正文、身份、目标、通知、回执与权限各自独立。

**2.1.0 本地候选采用直发。** 玩家首次发言前确认一次现行规则，发帖和评论随后直接可见。举报不自动隐藏内容，站长可在「我的」核验身份后管理全部公开内容。见[双圈直发与站长管理](circles-direct-1229.md)。通用默认设置及已发布版本未切换。

## 开关和会话

- `PUBLIC_WORLD_CIRCLE_V1` 默认关闭。只有启用账号服务且该值明确为 `true` 才注册玩家接口。客户端同时检查 `GET /public/v1/config` 的 `world_circle.enabled === true` 和已登录状态。旧配置缺字段时隐藏入口。海姆圈和云端聊天记录各自独立开关。
- 直发另启用 `PUBLIC_WORLD_DIRECT_V1`，公开配置返回 `world_circle.direct_publish`。不要同时开启旧版 `PUBLIC_WORLD_REVIEW_V1`。
- 向 `/public/v2/world` 下表列出的路径发送同源 POST，使用 JSON 对象、当前登录 Cookie 和单个 `X-Snow-Record-Session` 请求头。请求头取自当前页面 `GET /public/v2/account` 的 `session_id`，用于检测切号。每次操作在数据库事务内重新验证账号和会话。拒绝查询参数、额外字段和携带 `X-Snow-Recovery-Only` 的写操作。响应禁止缓存。
- 切换账号、登录会话变化、退出或注销时清除广场的动态、草稿、回复目标、屏蔽、通知和案件状态。丢弃旧会话异步响应。不得替换请求头后重发前一账号的操作。世界圈内容不进入聊天状态、记忆、来信、角色摘要、推送、搜索、附件、海姆圈通知或模型调用。
- 玩家成功响应均含 `me`、`unread` 和本次操作采用的服务器时间 `server_ms`。登录后可直接浏览，设置公开昵称前需确认本版规则。未创建身份时 `me` 为 `null`，服务端不会代填账号名。创建后 `me` 为 `{player_id,nickname}`。同名玩家显示完整公开 ID，例如「晨星 · wp_01abc234def5」。改名保留 ID，历史内容显示新昵称。绝不展示邮箱、账号 ID、设备、会话或登录凭据。

## 玩家操作

字段名后的问号代表可选。所有列表均含 `items` 和 `next_before`。首屏不传 `before`，后续传回上页的数值 `next_before`，为空时停止。每页默认 20 项，范围 1 至 30。不同列表的游标分别保存。

| 路径 | JSON 请求字段 | 额外成功字段 |
| --- | --- | --- |
| `/feed` | `before?`、`limit?` | 最新帖子列表、`rules`、`mute`、`violation_count` |
| `/rules` | `{}` | `rules`、`mute`、`violation_count` |
| `/accept` | `version`、布尔值 `accepted: true` | 与 `/rules` 相同，无须已有昵称 |
| `/profile` | `nickname`，1 至 20 字 | 更新 `me` |
| `/detail` | `post_id` | `post`，含可见评论树 |
| `/post` | `request_id`、`text`，1 至 1000 字，`title?` 单行 1 至 80 字 | `post`、`idempotent_replay` |
| `/comment` | `request_id`、`post_id`、`reply_to?`、`text`，1 至 400 字 | `post`、`idempotent_replay` |
| `/like` | `post_id`、`comment_id?`、布尔值 `liked` | `post`，重复设为同一状态无副作用 |
| `/delete` | `post_id`、`comment_id?` | `deleted: true`，仅限作者 |
| `/notifications` | `before?`、`limit?` | 世界圈内的互动通知列表 |
| `/read` | 1 至 100 项的 `notification_ids` 数组 | 更新 `unread`，无效项令整批回滚 |
| `/block` | `player_id`、布尔值 `blocked` | `blocked` |
| `/blocks` | `before?`、`limit?` | 自己屏蔽的玩家列表，每项为 `{player_id,nickname}` |
| `/report` | `post_id`、`comment_id?`、`reason`、`text?`，说明 1 至 400 字 | `case_id` |
| `/cases` | `before?`、`limit?` | 本人相关的处理回执 |
| `/appeal` | `case_id`、`text`，1 至 400 字 | `case_id` |

发帖和评论的 `request_id` 使用客户端新建的小写、带连字符的 UUID。断线后仅在原登录会话内以相同请求重试。相同账号重复提交相同内容仅返回已有结果。换内容会冲突，删除、到期或被屏蔽后重试也不会重发。其余引用均使用服务端返回的完整标识。公开玩家、动态、评论、通知、案件分别以 `wp_`、`wo_`、`wc_`、`wn_`、`wr_` 开头，海姆圈 UUID 无法用作世界圈引用，反向也不接受。

帖子与评论均含 `author: {player_id,nickname}`、`mine`、`text`、`created_ms`、`liked`、`like_count`。所有时间为 UTC 毫秒。前端按纯文本显示昵称、标题和正文。帖子另有 `post_id`、`comment_count`、`title`、`summary`。无标题时取正文首行前 80 字，摘要合并空白后取前 120 字。列表继续保留旧字段 `text` 全文。详情和写入返回的 `post` 附按发表先后排列的 `comments`。评论含 `comment_id`、`reply_to`、`floor`，可见的评论从 1 楼依次编号，避免泄露被屏蔽或已删除的楼层。只可回复同一篇帖子中可见的评论。直接评论帖子时省略 `reply_to` 或传 `null`。

互动通知含 `notification_id`、`actor: {player_id,nickname}`、`kind`、`post_id`、`comment_id`、`created_ms`、`read`。评论通知发给帖主，回复通知发给被回复者，点赞通知发给对应作者。`kind` 分别为 `comment`、`reply`、`like`。动态点赞的 `comment_id` 为空。自己与自己的互动不发通知。撤赞时撤回相应通知。

## 滚动保留 30 天

**从根帖发布时刻算起，满 30 × 24 小时整帖到期。** 无论是否在当天结束、是否刚收到评论、点赞或举报，都不会延长。标题、正文、楼层和全部回复共用根帖期限。根帖、互动通知、仍有原文的玩家及审核案件返回 `expires_ms`，值为根帖的 `created_ms + 2592000000`。不能用评论、通知或举报自身的创建时间计算。客户端可按 `expires_ms - server_ms` 计算剩余时间，页面恢复时需复查。玩家不能传入时间或修改期限。

| 到期时 | 接口和保留内容 |
| --- | --- |
| `server_ms >= expires_ms` | 服务端在分页和计数前排除整帖及通知，停止占用 500 帖容量。详情、删除、回复、赞与撤赞、举报和发言重放均无法访问原目标。失效通知混入标记已读请求时整批回滚。解除屏蔽、恢复账号或审核通过均不会让到期内容重新可见。 |
| 尚未处理的举报 | 随原文到期关闭，玩家回执及管理队列不再列出。旧案件号无法调取说明或继续裁定，不自动记违规。仅下架而未处罚的案件随原文清除。 |
| 已警告或禁言 | 自动删除不解除处罚、不重置计数、不改变禁言期限。只有受处置作者和审核端可继续查阅独立的处罚与申诉记录，`deleted=true`、`expires_ms=null`。审核端不再提供原文、上下文或举报材料。已提交的申诉继续处理，尚未申诉的作者仍可申诉一次。复核撤销只影响对应处罚，无法重建原帖。 |
| 旧客户端重试 | 独立发布回执保留加密的请求指纹和条目标识，不复制正文。即使原文已清除，也能阻止同一请求重新发帖。回执在删除账号时随公开身份清理。屏蔽关系和规则确认各自独立。 |

[服务端清理函数](../../backend/snow_app/world_circle/retention.py)使用已开启事务的数据库连接，`purge(db, now_ms, limit)` 返回本批实际删除的根帖数。时间来自服务器。每次最多按发布时间、根帖 ID 顺序选取 100 帖。数据库外键同步清除标题、正文、回复、楼层路径、点赞、通知、原案件、举报和分类。PostgreSQL 跳过正在互动或处理的根帖，不占用世界圈写游标。SQLite 和 PostgreSQL 均由调用方统一提交或回滚。

[账号维护任务](../../backend/snow_app/accounts/runtime.py)默认每 15 分钟运行，世界圈每轮最多处理 8 个独立批次。启用账号维护并完成迁移后，关闭发帖入口或作者不再登录，已发布内容也会自动清理。物理删除可能因批次积压、锁冲突或停机延后，到期访问限制即时生效，不依赖维护进度。

## 发言规则与直发

完整文字及版本号只维护在 [rules.py](../../backend/snow_app/world_circle/rules.py)。直发使用 `DIRECT_VERSION`（`world-rules-2`），旧版使用 `VERSION`（`world-rules-1`）。改规则时更新相应版本。登录后随时可查看 `rules.text`。首次发言或规则更新时，玩家需主动勾选同意，再将 `rules.version` 和 `accepted: true` 交给服务端。`rules.accepted_ms` 为空表示尚未确认，重复确认同一版保留最初时间。确认按账号和版本记录，不会自动建立公开身份。

直发模式保留账号校验、禁言、公开昵称、防冒用、长度、纯文本格式及去重约束。兼容字段 `rules.filter_ready` 在正常直发时为真，无需加载词表。发言不进入待审队列。举报和申诉只在站内处理，不投递邮件。

### 站长紧急只读

仅拥有单独管理资格的在任站长可从「设置 → 聊天 → 世界圈 → 验证并设置」或「世界圈管理」切换。前者只读开关状态，不取帖子和举报。两处均须重新验证身份，管理凭证只在本次窗口内有效。退出、超时和撤权都会锁定管理操作，已设定的只读状态继续生效。

玩家接口返回布尔值 `read_only`。开启后禁止新帖、评论、回复、赞与取消赞、修改已有昵称。保留浏览、已读、删除自己的内容、屏蔽与解除、举报、申诉和站长处理。首次举报者可按原规则设置第一个昵称。旧版已成功的原样请求只核对回执。新发布被拒绝时返回 409 `world_read_only`，客户端保留编辑中的草稿。海姆圈和私聊独立。

在站长的同源登录会话中，`POST /public/v2/world/owner/status` 返回 `mode`，包含 `read_only`、`revision` 和 `changed_ms`。确认后向同一路径下的 `mode` 提交布尔值 `read_only` 和当前 `revision`。状态切换与公开写入共用世界圈写锁。并发旧版本返回 409 `world_mode_changed`，响应丢失先查 `status`，不得自动反转。每次实际切换在 `acct_world_mode` 追加版本、状态、时间和操作者代号。普通用户只能看到只读状态。

### 旧版过滤模式

以下过滤和私有词表配置仅用于关闭直发后的旧版回归。

服务端在设置昵称、发帖、评论及回复时重新核对禁言、当前版本确认、`rules.filter_ready` 和词表。发帖时复检当前昵称，标题与正文还会拼接检查，避免拆开关键词。已成功的请求原样重放只查询现有回执，旧的无标题发帖和无上级评论沿用原请求指纹。过滤故障期间仍能阅读、删除自己的内容和处理已有申诉。

| 状态 | 接口反应 |
| --- | --- |
| 未确认、旧版或未同意 | 409 `world_rules_required`，重读 `/rules` |
| 正式词表缺失、不可读、内容或摘要无效，或没有有效的在任审核授权 | 503 `world_filter_unavailable`，禁止写入新发言 |
| 普通命中 | 422 `world_content_rejected`，`detail.category` 只给中文类别，不回显命中词 |
| 自伤相关命中 | 422 `world_support`，显示 `detail.message` 的支持性提示，未公开、不记违规 |
| 已禁言 | 403 `world_muted`，`detail.mute` 与列表相同，包含原因和期限 |

求助提示依据[世界卫生组织中文问答](https://www.who.int/zh/news-room/questions-and-answers/item/suicide)核对，核对日为 2026-12-28。有眼前危险时请联系当地急救中心，请信任的人陪伴，也可向医生或心理健康专业人员求助。不会按 IP 推测地区，不向求助机构或其他第三方发送内容。

### 私有词表

正式环境同时核对 `PUBLIC_WORLD_FILTER_SHA256` 和在任审核授权，任一缺失则新发言暂停。旧回执、删除、举报和申诉保留。按[启用检查](activation-readiness.md)核定私有文件，对使用过滤的托管进程也核对同版摘要。由 API 进程的 `PUBLIC_WORLD_FILTER_PATH` 指向只读 UTF-8 JSON 普通文件。建议使用独立挂载的 `/run/project-snow-private/world-filter.json`，不要放入公开仓库、静态资源、日志或配置响应。路径为空时不提供词表。每次使用重新读文件，内容相同时复用解析结果，文件失效立即停发。单文件上限 2 MiB。下例完全由测试假词组成，不可用于开放。

```json
{
  "version": 1,
  "terms": {
    "politics": ["样本甲"],
    "sexual": ["样本乙"],
    "illegal": ["样本丙"],
    "self_harm": ["样本丁"]
  },
  "aliases": {"樣": "样", "漾": "样", "夲": "本"}
}
```

四个必填类别均为非空字符串数组。另可填 `privacy`、`spam`、`abuse`、`other`。每个词归一后 1 至 64 个字符。`aliases` 可选，以一对一映射把繁体、异体和常见谐音归为同一个字，避免链式映射。[纯匹配模块](../../backend/snow_app/content_filter.py)对词条和输入同时做 NFKC 和大小写归一，跳过空格、标点、装饰符与表情，再按映射检查。繁简、谐音覆盖范围取决于私有映射和词条，不能判断讽喻、事实真伪或作品授权。原有联系方式、链接、伪装管理员及控制字符检查继续生效。全程本地执行，匹配模块不接触账号、帖子库或模型。

**来源与授权。** 测试材料为项目自编合成词和别名，没有下载第三方词库。尚无获准用于正式运营的词表。启用前需由负责人提供或审定自编或已获许可的版本，私下留存来源、使用授权、版本和复测记录。用 [test_world_filter.py](../../tests/test_world_filter.py) 的 20 条独立样例和 100 条主题回复组合，合成词表下误拦 0/120（0%）。这只能验证处理流程，正式词表更换后需用独立的正常讨论、变体及边界样例复测。

## 屏蔽、删除与举报

- 屏蔽后双方都看不到彼此的动态、评论、点赞或相应通知。回复链中任一上级不可见时，整条下级分支也隐藏。计数、详情、互动和标记已读使用相同规则。解除后仍存在的内容可恢复显示。第三位玩家按自己的屏蔽关系浏览。
- 作者可以按已有 ID 删除自己未到期的内容，包括被隐藏的内容。删除帖子或评论会清除对应正文、下级回复、关联赞、通知、举报说明和原案件。删除帖子也会清除标题。独立的发布回执、已生效的警告和禁言及其加密处理记录仍保留，删除上级内容也不会绕过处罚或丧失申诉权。注销冷静期内隐藏该账号的内容和互动，恢复账号可重现尚未到期的内容。注销到期后由数据库级联清除该公开身份及相关记录。
- `reason` 保留 `spam`、`abuse`、`privacy`、`other`，增加 `politics`（涉政）、`sexual`（色情低俗）、`illegal`（暴力或违法）。只能举报当前可见的他人帖子或评论。同一玩家重复提交相同举报返回原回执。不同玩家对同一条目的待审举报合并成一个案件，各自保留分类。举报本身不会自动下架。
- `/cases` 返回 `case_id`、`role`、`post_id`、`comment_id`、`reason`、`created_ms`、`status`、`can_appeal`。举报人 `reporter` 只看到自己的分类及进度。作者 `author` 从下架起看到处置，并可见 `penalty`、处罚时的 `violation_count`、`until_ms`、`lifted` 和 `deleted`。双方都看不到举报人身份、他人的说明或后台备注。作者仅在 `can_appeal` 为真时可提交一次申诉。相同申诉重复提交无副作用。
- `/feed`、`/rules`、`/accept` 的 `violation_count` 为本人的累计有效违规次数。每次警告或禁言只计一次，禁言到期或单独解禁仍计数，复核撤销后不计。`mute` 为 `null` 或 `{case_id,reason,until_ms,can_appeal}`。永久禁言的 `until_ms` 为 `null`。多个案件并存时优先显示永久禁言，其余按最迟结束时间显示，单独解除一个案件不会解除其他案件的禁言。

## 站长在线管理

见[双圈直发与站长管理](circles-direct-1229.md)。获授权的在任站长通过同源接口处理全部帖子、评论、举报和申诉。旧私有凭证、反馈管理令牌与普通账号均没有站长权限。

## 私有审核端（仅旧版）

正式审核使用[独立的账号审核授权和私有审核台](review-access.md)。在 App 侧仅验证本人并发放一次性凭证。管理页面、案件和处置接口只存在于单独的回环服务。既有反馈管理员令牌仅保留给原用途。普通合成演示使用独立的开发令牌及临时数据库，不能代表正式授权。

1. 迁移至 `20261230_0030`。核对在任管理员，单独授予世界圈管理资格。生产默认不开。当前未核验、未写入任何正式账号。退回不识别只读策略的旧服务前，先关闭世界圈和直发入口，保留审计表。
2. 私有进程使用 [独立配置](../../ops/world_review/compose.review.yml) 的 `backend.snow_app.world_circle.private:create`。API 和私有进程分别要求账号服务、世界圈和 `PUBLIC_WORLD_REVIEW_V1`，各自需要同一候选库的受限角色和账号密钥环。管理端不挂私有词表、库所有者连接或反馈令牌。
3. 手机「我的」或桌面「账号与记录」中打开「审核中心」。[openReview](../../public_frontend/ui/review.js) 使用 `.stack`、`.field`、`.note` 和原通用弹窗，处理重新验证、生成中、失败、已领、到期、锁定、网络不明和切号。普通账号不显示入口。
4. 同源 `POST /public/v2/account/review-unlock` 绑定当前登录，使用重新验证结果签发最多两分钟的一次性凭证。私有 `POST /admin/v1/world/exchange` 单次兑换，自重新验证起最长十分钟。原会话先到期则提前失效。私有 `/status` 检查状态，`/leave` 退出，账号端 `POST /public/v2/account/review-lock` 远程锁定。字段、错误、隐藏与清空、撤权及审计见[权限说明](review-access.md)。

页面入口见 [console.html](../../backend/snow_app/world_circle/console.html) 和 [console.js](../../backend/snow_app/world_circle/console.js)。`.world-review` 内有 `.review-login`、`.review-tools`、`.review-list` 和 `.review-case`。案件包括 `.review-original`、`.review-context`、`.review-reports`、`.review-history`、`.review-decision`。分别处理未验证、验证失败、加载、空队列、待处理、已删除、申诉复核、网络异常和并发状态变化。管理端以纯文本显示所有材料，操作时需填写审核说明并确认。

- POST `/admin/v1/world/cases` 接受 `before?`、`limit?` 和 `status?`。响应含 `server_ms`，按最近处置顺序返回目标、公开作者、标题和原文、原帖或直接上级、至多三条直接回复、累计有效违规次数、当前禁言、举报总数、前三条举报说明、`next_offset` 与处理记录。原文被删除或到期后，保留已处罚案件的处理记录和申诉，`deleted=true`、`text=null`，不再展示原文、上下文和举报。审核者只应按实际处理需要查阅。
- POST `/admin/v1/world/reports` 接受 `case_id`、`offset?` 和 `limit?`。每页 1 至 100 条，默认 20。按时间先后返回 `items` 和 `next_offset`。传回非空的 `next_offset` 可继续查阅，省略偏移量则从第一条开始。举报条目只含分类、说明和时间。
- POST `/admin/v1/world/decide` 接受 `case_id`、`action`、`text`。必填处置说明为 1 至 400 字。仅警告或禁言时可另填核实后的 `reason`，省略时沿用首项举报分类。返回 `case_id` 和 `status`。审核员决定处理方式，系统只提示次数。相同决定可安全重放，互斥的并发决定只会生效一次。案件状态和经过加密的处理记录在同一事务内更新。

| 当前状态 | 可执行的操作 | 新状态及效果 |
| --- | --- | --- |
| `pending` | 审核端 `dismiss` | `dismissed`，保留内容 |
| `pending` | 审核端 `remove` | `removed`，隐藏该内容及下级回复和互动 |
| `pending` | 审核端 `warn`、`mute_7d`、`mute_30d` 或 `mute_forever` | `removed`，隐藏分支并立即警告、禁言 7 天、30 天或永久禁言 |
| 已禁言 | 审核端 `unmute` | 只解除本案禁言，保留已作出的处置和申诉进度 |
| `removed` | 作者 `/appeal` | `appealing`，复核前继续隐藏 |
| `appealing` | 审核端 `uphold` | `upheld`，维持下架 |
| `appealing` | 审核端 `restore` | `restored`，撤销对应警告、禁言和计数，按屏蔽和账号状态恢复显示。已删除或到期的内容无法恢复 |

### 提醒邮件（仅旧版）

每条新举报或新申诉在同一笔事务中写入一次 `acct_world_email_outbox`。重复提交不会重复入队。仅包含随机投递号、事件类型、尝试次数和下次尝试时间。沿用 `backend.snow_app.feedback_worker` 及其反馈邮箱配置。上线前需确认 `PUBLIC_FEEDBACK_EMAIL_TO` 为负责人指定的管理邮箱，并核对发件人与 SMTP 配置。配置不全时不发，事件留在队列中。

工作进程每轮最多领取 10 条，轮次间等待 30 秒。领取后保留 120 秒，失败从 60 秒开始退避，最长 1 小时，成功即删。邮件只提醒有新举报或新申诉，不含昵称、案件号、帖子、举报说明、申诉、处置原因或令牌。邮件角色新增权限仅限此队列的读取、删除与更新尝试次数和下次领取时间。若 SMTP 已收信而进程在删除前中断，恢复后可能重复收到同一投递号的提醒。

## 限制与验证

公共昵称允许文字、数字、下划线、横线、点、空格和间隔点。开放前仍须核查身份核验适用性和举报响应流程。自动化测试不代表合规或人工验收。

每个公开身份最多保留 500 篇未到期动态，每帖最多 100 条评论及回复。站点已有频率限制继续生效。另按账号对实际变化计数，删除内容不会恢复发帖额度。

| 操作 | 滚动 1 分钟 | 滚动 24 小时 |
| --- | ---: | ---: |
| 设置昵称 | 3 | 10 |
| 发帖 | 3 | 30 |
| 评论及回复 | 10 | 200 |
| 赞与撤赞 | 30 | 500 |
| 屏蔽与解除 | 20 | 200 |
| 举报、申诉各自 | 4 | 20 |

未登录或过期返回 401。切号或注销冷静期返回 409 `record_session_changed`。未取昵称、重复请求冲突、案件冲突、动态或评论容量耗尽分别返回 409 `world_profile_required`、`request_id_conflict`、`world_case_conflict`、`world_posts_full`、`world_comments_full`。目标不可访问和不存在统一返回 404。格式错误或内容过滤返回 422 `invalid_request` 或 `world_content_rejected`。频率超限返回 429 `world_rate_limit` 或站点限流错误。密文校验失败时返回 503 `world_unavailable`。

### 迁移与回退

原表来自 `20261226_0023`。[迁移 0026](../../migrations/versions/20261228_0026_world_forum.py) 接在 `20261228_0025` 之后，仅增加以下六张表与相应索引，不修改旧表及旧密文格式。

| 新表 | 内容及生命周期 |
| --- | --- |
| `acct_world_acceptance` | 按账号和规则版本保留首次确认时间，账号删除时级联清除 |
| `acct_world_title` | 只保存显式标题的密文，随帖子删除 |
| `acct_world_category` | 案件首项举报的新分类，旧 `reason` 保留 `other` |
| `acct_world_report_category` | 每位举报人的新分类，旧 `reason` 同样保留 `other` |
| `acct_world_penalty` | 处罚、申诉和复核记录，关联公开身份。删除帖子后仍可复核，作者账号注销到期后清除 |
| `acct_world_email_outbox` | 无正文的管理提醒队列，送达后删除 |

[迁移 0027](../../migrations/versions/20261228_0027_circle_retention.py) 为世界圈增加根帖专用索引 `acct_world_expiry`，按 `(created_ms, entry_id)` 确定清理顺序，不改旧密文。启用自动清理前需完成该迁移。

[迁移 0029](../../migrations/versions/20261229_0029_world_review.py) 在 [0028 旧帖保护](legacy-heim.md) 后独立增加在任审核资格和一次性会话摘要。API 不能任命审核员，换任必须重授。

账号与公开身份的映射仅存在于身份表中。昵称、标题、正文、发布回执、举报说明、申诉和审核记录使用独立用途的账号密钥加密。密文校验绑定行标识和关联字段，新增的标题、分类校验和处罚记录纳入现有 `AccountStore.reseal` 轮换。索引和关系保留公开 ID、关联、顺序、时间、状态、原因和处罚类型。回退前关闭世界圈和私有审核入口并保留新表及密钥环。旧版能读取无标题帖、正文和旧分类，能级联清理已注销账号，但不会执行新版确认、私有词表、禁言和到期访问限制。

### 此前的兼容验证

2026-12-28 使用合成账号、临时数据库、合成词表和模拟邮件。

| 范围 | 验证结果 |
| --- | --- |
| `tests/test_world_retention.py`、`test_world_store.py`、`test_world_filter.py`、`test_world_routes.py`、`test_world_mail.py` 和 `test_account_mail_worker.py` | 37 项通过，覆盖 30 天前后 1 毫秒、同一请求重放、服务器时间、通知和屏蔽、待审及已处罚案件、维护调用和事务回滚，另含版本确认、过滤、隔离、密钥轮换和提醒邮件 |
| `tests/test_world_store_postgres.py`、`tests/test_world_migration_postgres.py` | 协调端临时 PostgreSQL 17.11 共 23 项通过，覆盖 8e9ebe8b 旧版应用→0026→旧版应用与 0027 扩展后的过期重放、账号清除、受限角色、并发举报与申诉、出件领取、到期及跳过正在互动的根帖。最新 0027 复核见[双圈交付记录](circles-handoff.md) |
| `tests/browser/test_world_admin.py` | Chrome 159 定向回归通过，离线接入实际私有 ASGI 接口，覆盖令牌失败、纯文本渲染、禁言和申诉撤销。到期显示另含接口和本机回放验证 |

没有联网发送邮件、使用正式词表、访问真实账号或变更服务器。未运行全平台、旧浏览器或截图验收。
