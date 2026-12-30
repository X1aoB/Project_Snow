# 小吉终端 2.1.0 双圈直发与站长管理

2026-12-29 本地候选。适用范围为当前 2.1.0 工作树。此次决定取代旧交接中关于世界圈词表、私有审核台、邮件提醒和等待开放的要求。曾经构建的客户端与生产环境没有随本次工作树修改而更新。正式账号未查询、未任命、未授权。

## 站长如何使用

2026-12-30 更新。站长还可以通过「设置 → 聊天 → 世界圈 → 验证并设置」独立操作[紧急只读](world-circle.md#站长紧急只读)，无须先读取帖子。「世界圈管理」保留相同开关。海姆圈[消耗档位](heim-circle.md#自动授权费用与查询)由各玩家自行设置。

1. 在首页「新鲜事」选择「海姆圈」或「世界圈」。手机端从「我的 → 世界圈管理」进入管理页。电脑端从「账号与记录 → 打开世界圈管理」进入。普通玩家与未单独授权的管理员都看不到站长入口。
2. 用当前账号重新验证。正式服务复用账号登录的验证方式与限流，不能用找回流程代替。合成站长预览选「获取验证码」，从本机页面的提示填入六位数字，不用自己的邮箱或密码。
3. 在「管理范围」选全部帖子、全部评论、玩家举报、玩家申诉或处理记录。按页查看当前可见的公开内容，支持处理未经举报的内容。这里不受站长个人屏蔽列表影响。评论显示原帖标题，无标题时取原帖摘要。举报者的账号信息不提供给站长。
4. 直接清理时选「移除帖子」或「移除评论」，核对目标，选择原因，再确认。移除会隐藏该条及下级回复，作者可申诉一次。直接移除不自动警告或禁言。处理举报时另可忽略、警告或禁言。处理申诉可恢复或维持，仍在禁言时可解除。处理备注不发给玩家。
5. 丢失操作回执时先刷新核对。不要重复点移除。退出、切到后台或达到十分钟时，页面清空管理内容并锁定。退出请求若未送达，服务器仍执行原有到期时间。重新验证会替换旧凭证。

## 发布与费用

| 场景 | 谁能看 | 发布、费用与保留 |
| --- | --- | --- |
| [世界圈](world-circle.md) | 已登录的玩家，纯公共文字广场 | 首次发言确认当前规则并设置公开昵称。帖子和评论直接公开，不查敏感词库、不经事前审批、不调用模型。举报不会自动下架或处罚，举报和申诉留在站内，不另发邮件。原帖满 30 天到期，下级回复、点赞、通知随之清理。必要的处罚和申诉记录按原规则保留。 |
| [海姆圈](heim-circle.md) | 仅本账号与本账号的角色 | 不混入其他账号、世界圈帖子或举报。玩家帖可赞评、不可收藏，满 30 天到期。角色帖未收藏满 7 天到期，已收藏持续保留，满 30 天后只在收藏里查看。[历史动态保护](legacy-heim.md)单独执行。 |
| 海姆角色自动互动 | 授权账号 | 首页 → 新鲜事 → 海姆圈 → 开启自动互动。阅读费用，主动勾选同意使用指定线路并确认。账号、线路、型号保持一致时同一授权持续有效，可撤销。更换绑定后须重新确认。单次邀请和后台来信另计。 |
| 天气和日程 | 与本次海姆话题相关的角色 | 默认模拟天气与季节。自愿选城且话题需要时由天气接口取数，不申请定位，不向模型发起搜索。生成角色发言仍可能消耗已授权的线路额度。 |

海姆现有排期每天选 6 位角色，全天随机安排，免打扰只约束提醒。当前启用前台执行，离开网页后没有常驻海姆进程，不能保证离线时准点生成。页面恢复后的补做沿用已有上限。预览中的生成、天气、验证码均为本机模拟，不能据此估算真实模型价格。

## 候选开关

以 [2.1.0 候选文件](../../ops/candidate-flags/2.1.0.env) 和 [离线检查](activation-readiness.md) 为准。仅改服务端功能开关不会任命站长。

| 选项 | 本地候选 | 含义 |
| --- | --- | --- |
| `PUBLIC_ACCOUNTS_V1` | true | 同一登录体系，双圈数据分开 |
| `PUBLIC_HEIM_CIRCLE_V1`、`PUBLIC_HEIM_AUTO_V1`、`PUBLIC_WEATHER_V1` | true | 提供海姆入口、前台授权和自选城市 |
| `PUBLIC_HEIM_AUTO_WORKER_V1` | false | 未启动托管生成 |
| `PUBLIC_WORLD_CIRCLE_V1`、`PUBLIC_WORLD_DIRECT_V1` | true | 开启广场、直发和站内管理能力 |
| `PUBLIC_WORLD_REVIEW_V1` | false | 禁用旧私有台配对。同开两种管理方式会拒绝启动 |

当前模式无需提供 `PUBLIC_WORLD_FILTER_PATH` 和摘要。请勿将旧配置混入此候选。旧过滤模式仍可独立回归，缺少材料时不会自动切换到直发。两种模式分别确认 `world-rules-1` 和 `world-rules-2`。保留 `rules.filter_ready` 兼容已有客户端。直发模式中该值为真，仍校验发言规则确认、账号状态、禁言、频率、身份保留名、纯文本格式、会话与幂等请求。

## 代码及接口

- [账号路由](../../backend/snow_app/accounts/routes.py) 仅对同时具备在任席位和独立授权的有效账号返回 `world_review.online`。公开配置仅含功能状态。`POST /public/v2/account/review-unlock` 验证本人，签发不超过原登录有效期及十分钟的管理会话。`review-lock` 可撤销授权下的临时访问。
- [在线管理](../../backend/snow_app/world_circle/owner.py) 仅接受同源 POST。`/public/v2/world/owner/` 下的 `entries` 按 `post` 或 `comment` 分页，`cleanup` 同时校验原帖和目标。`cases`、`reports`、`decide` 用于案件，`status`、`leave` 用于当前会话。只有登录 Cookie 不能操作。每次同时检查 `X-Snow-Record-Session`、`X-Snow-World-Session`、账号、席位、授权及有效期。拒绝查询串、恢复模式和旧私有台凭证。
- [访问校验](../../backend/snow_app/world_circle/reviewer.py) 复用 0029 的授权与访问表，凭证仅存摘要。签出、换任、撤权或新验证使旧凭证失效。旧页面退出只撤销自己的临时会话，不干扰新页面。没有通过网页授予管理资格的接口。
- [处理规则](../../backend/snow_app/world_circle/moderation.py) 对已有真实举报复用待处理案件。直接移除不虚构举报人。只处理仍可见的精确目标。重复、过期、错配或已删除的目标不产生二次处置。处置记录包含操作者代号、时间、理由和结果。
- [管理页](../../public_frontend/ui/world-owner.js) 从 [入口](../../public_frontend/ui/review.js) 按需加载，复用登录弹窗和现有 `sheet`、`.grp`、`.stack` 样式。管理弹窗为 `dialog.world-owner`。凭证只保留在当前弹窗内存中，原文以纯文本显示。请求不写入 PWA 缓存。保留 Claude 已完成的布局和动效。
- [圈子页面](../../public_frontend/ui/circles.js) 在动态慢加载期间也可以打开费用确认。加载结束时不得将未勾选的确认按钮启用。旧设置页测试等待具体动态出现，避免把「正在读取」当作最终结果。

### 字段及异常

`GET /public/v1/config` 的 `world_circle.enabled` 与 `direct_publish` 控制当前模式。`GET /public/v2/account` 的 `world_review.available` 与 `online` 用于选择入口。未经授权时不返回该对象。验证成功返回 `ticket` 和 `valid_ms`。新凭证放在管理请求的附加请求头里，不能放进链接或本地存储。

`entries` 接受 `kind`、`limit` 与可选 `before`。客户端每页 10 条，返回 `items`、`next_before` 和 `server_ms`。每条含 `post_id`、可空的 `comment_id`、公开作者、时间、标题与内容。`cleanup` 接受 `post_id`、可选的 `comment_id`、`reason` 和 `text`。原有案件分页与处置状态沿用[世界圈约定](world-circle.md)。以下使用既有错误码。

| 场景 | 处理 |
| --- | --- |
| `session_expired`、`record_session_changed` | 结束管理，重新确认当前登录 |
| `confirmation_required`、`confirmation_mismatch`、`review_unavailable` | 重新验证本人。核对活跃账号、在任席位、独立授权与有效期 |
| `world_entry_missing`、`world_case_missing`、`world_case_conflict` | 刷新再核对目标和当前结果，不代替玩家创建举报 |
| `world_rules_required`、`invalid_request`、`world_rate_limit` | 依次核对当前规则版本、请求格式与发言频率 |

`openReview` 先核对登录和权限，`openOwner` 进入验证流程。空列表、加载、失败、结果未确认等状态用 `[role=status]`，卡片用 `article.grp.stack`，确认框引用原文用 `.quoted`。处理期间禁用并发操作。管理请求失败时不自动重发，权限失效关闭弹窗。玩家端的未登录、未授权、生成中、禁言、历史收藏与配额状态沿用[圈子交接](circles-handoff.md)中的对应页面。

## 本地复核

在 `App` 目录运行，每次启动用独立的合成数据库。任选一个预览命令，查看本机控制台给出的地址。站长预览只向合成账号提供页内验证码。不要输入实际密钥或正式身份。

```sh
python -B -m scripts.preview_circles --direct
python -B -m scripts.preview_circles --owner
```

检查 [直发和授权](../../tests/test_world_direct.py)、[浏览器交互](../../tests/browser/test_world_direct.py)、[PostgreSQL 最小权限及并发](../../tests/test_world_review_postgres.py)、[开关检查](../../tests/test_check_210_readiness.py) 和 [候选包](../../tests/test_candidate_210_bundle.py)。数据库测试只允许使用可销毁的本地合成集群。特别复核丢失回执、慢加载、旧标签页、重验、撤权和撤回后的评论树。WebKit 自动化不代表 iPhone 真机验收。

### 2026-12-29 定向复测

最终选定的 8 组回执共 504 项通过，无失败或跳过。包含不同浏览器引擎对同一场景的复跑。另核对 7 项 PWA 源码检查、资源清单及定向静态检查。自动化结果不代表人工批准。

| 范围 | 通过 | 覆盖 |
| --- | ---: | --- |
| 账号、双圈与候选约束 | 336 | 规则版本、授权、权限、会话、模拟费用、天气、到期和兼容回归 |
| 真实 PostgreSQL 隔离库 | 90 | 迁移和回退、受限角色、并发移除同一帖子或同一评论只有一次成功 |
| 存储测算 | 7 | 合成数据及临时集群，含旧模式 |
| 本机 Caddy | 19 | 访问控制、公开页面索引头、PWA 静态资源和回退 |
| 临时候选包 | 4 | API 选项、资源和版本匹配 |
| Chrome | 34 | 双圈切换、费用确认、站长管理与丢回执、撤权 |
| WebKit、Chromium 91 | 各 7 | 首次发言、费用同意、移动和桌面管理、撤权及故障恢复 |

未连接正式服务、外部模型、天气或真实邮箱。未用真实 iPhone、Android WebView 91 或已分发安装包核验。现有本机预览使用临时站长账号。真实账户的核验、隐私与规则定稿、生产启用仍由小B决定。

## 正式启用前与回退

1. 发布另取具体验收回执，确认 0030、有限权限、容量、旧帖保护、备份与回退，核对[隐私文案草稿](privacy-changes.md)。本地候选尚未部署到生产。
2. 届时在已批准且配置正确的私有数据库管理终端运行 `python -B -m backend.snow_app.world_circle.appoint check`。邮箱只在无回显提示中输入。资格须与已核实的在任站长一致。若未授权，须经批准单独执行同一命令的 `grant` 操作，再用 `check` 复核。该命令不能任命或变更管理员席位。
3. 用本人账号完成验证，并以普通账号交叉核对入口与数据隔离。发布对外开放前确认站长能正常管理和接收站内举报。授权失效会立即阻止后续管理请求，直发不会因此自动停止。若无法值守，应按批准流程暂停世界圈。
4. 停用时先锁定管理页，需要撤权时使用上述私有命令的 `revoke`，再检查失效。关闭世界圈时同时关闭世界圈和直发两个开关，不切换到缺少配置的旧模式。保留申诉渠道、扩展表、密钥环、处置记录、费用回执和备份。海姆可独立关闭自动执行，待核对的付费调用不自动重试。

## 文件索引

相对 `App` 的本轮增量。保留本工作树先前的改动，以下仅列本次接续的用途。

| 文件 | 本轮变化 |
| --- | --- |
| `backend/snow_app/accounts/routes.py` | 账号路由按席位、登录和独立授权开放在线验证与管理接口。 |
| `backend/snow_app/config.py` | 增加直发配置，通用默认关闭。 |
| `backend/snow_app/heim_circle/topics.py` | 直发模式跳过旧版共用词表，保留海姆上下文及输出约束。 |
| `backend/snow_app/public_main.py` | 公开配置按需说明世界圈是否直发。 |
| `backend/snow_app/world_circle/admin.py` | 阻止直发时挂载反馈管理或旧版私有审核入口。 |
| `backend/snow_app/world_circle/appoint.py` | 区分站长资格核对、授权、撤权与页面验证。 |
| `backend/snow_app/world_circle/contracts.py` | 为内容列表和移除定义输入格式，拆分纯文本校验与旧过滤流程。 |
| `backend/snow_app/world_circle/moderation.py` | 实现未经举报的内容清理和原帖摘要，复用真实案件并隔离站内通知。 |
| `backend/snow_app/world_circle/owner.py` | 提供同源的站长内容、案件和访问会话接口。 |
| `backend/snow_app/world_circle/private.py` | 禁止在直发配置下启动私有审核服务。 |
| `backend/snow_app/world_circle/reviewer.py` | 签发短期站内凭证并逐次核对登录、授权、席位与时限。 |
| `backend/snow_app/world_circle/routes.py` | 按显式配置选择直发或历史策略。 |
| `backend/snow_app/world_circle/rules.py` | 区分直发与历史发言规则版本和确认记录。 |
| `backend/snow_app/world_circle/store.py` | 保留身份、频率及回执约束，直发时不加载词表。 |
| `docs/2.1.0/activation-readiness.md` | 更新离线检查示例和旧版过滤演练范围。 |
| `docs/2.1.0/candidate.md` | 同步候选开关和停用次序。 |
| `docs/2.1.0/circles-direct-1229.md` | 记录本轮站长操作、接口、验证和逐文件改动。 |
| `docs/2.1.0/circles-handoff.md` | 更新交接入口，区分最新决定和历史说明。 |
| `docs/2.1.0/heim-circle.md` | 说明海姆前台授权、慢加载与词表边界。 |
| `docs/2.1.0/heim-content.md` | 说明模拟天气、自选城市和海姆输出检查。 |
| `docs/2.1.0/privacy-changes.md` | 更新供人工审阅的受众、数据和人工处理文案。 |
| `docs/2.1.0/review-access.md` | 将旧版私有台配对步骤标为旧模式。 |
| `docs/2.1.0/world-circle.md` | 补充直发规则、站长管理与旧版过滤的适用条件。 |
| `ops/candidate-flags/2.1.0.env` | 本地候选启用直发，保留原有海姆前台与城市天气，关闭私有配对。 |
| `ops/deploy.sh` | 将直发布尔变量纳入候选配置校验与回读。 |
| `public_frontend/assets-manifest.json` | 刷新前端资源文件及摘要。 |
| `public_frontend/ui/account.js` | 在电脑账号页为具备资格的站长提供管理入口。 |
| `public_frontend/ui/circles.js` | 更新举报说明并修复列表加载占用授权弹窗的问题。 |
| `public_frontend/ui/pages.js` | 按权限展示手机「我的」入口。 |
| `public_frontend/ui/review.js` | 按配置延迟加载站长页面，保留旧配对分支。 |
| `public_frontend/ui/world-forum.js` | 切换玩家可见的直发与旧模式提示。 |
| `public_frontend/ui/world-owner.js` | 实现站长列表、原因选择、移除确认、处置、申诉与页面锁定。 |
| `scripts/check_210_readiness.py` | 分离直发与旧私有服务依赖并检查冲突。 |
| `scripts/prepare_candidate_210.py` | 按最新开关读取和核对候选包。 |
| `scripts/preview_circles.py` | 增加普通玩家与站长两种隔离演示。 |
| `tests/browser/lanes.json` | 将新浏览器回归加入测试分组。 |
| `tests/browser/test_circle_features.py` | 在读取完成后核对回到设置时的动态内容。 |
| `tests/browser/test_world_direct.py` | 覆盖两端操作、授权、数据隔离、丢回执和撤权。 |
| `tests/test_candidate_210_bundle.py` | 校验候选包包含管理模块及正确的直发选项。 |
| `tests/test_candidate_210_contracts.py` | 校验环境与候选快照的布尔配置往返。 |
| `tests/test_check_210_readiness.py` | 覆盖直发材料和旧过滤配置冲突。 |
| `tests/test_heim_topics.py` | 验证海姆内容生成前后均不访问直发世界圈词表。 |
| `tests/test_pwa.py` | 覆盖管理接口不写入 PWA 缓存。 |
| `tests/test_world_direct.py` | 覆盖直发、禁止越权、清理、申诉、凭证失效和重复请求。 |
| `tests/test_world_review_postgres.py` | 用权限受限的 PostgreSQL 角色验证并发移除与最小授权。 |
