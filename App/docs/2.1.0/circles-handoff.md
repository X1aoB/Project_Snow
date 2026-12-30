# 小吉终端 2.1.0 圈子交接

> 2026-12-30 新增[账号消耗档位](heim-circle.md#自动授权费用与查询)和[世界圈紧急只读](world-circle.md#站长紧急只读)。新账号默认标准档且未启用自动互动。文末 0029 验证数字保留原来的测试范围。

> 2026-12-29 接续说明见[双圈直发与站长管理](circles-direct-1229.md)。当前本地候选已启用海姆前台自动互动、自选城市天气和世界圈直发。第三节与旧版演示中关于私有词表、审核台、邮件的说明只供历史回归。使用 `--direct` 或 `--owner` 验看当前策略。

**iOS 路线更新**　原生商店提交已暂停。由负责人转交 [Safari / PWA 前端任务](ios-pwa-handoff.md)。正式网页接入和 iPhone 真机验收仍在[核验表](ios-pwa-verification.md)单列。

**界面已接续**　首页模块和打开后的页面现在叫「新鲜事」，排版、按钮和审核页面按[界面交接](ui-handoff.md)的第二轮为准。本页写的接口、授权、费用和保留规则没有变。类名保留，举报、屏蔽、删除和邀请回应收进了每条内容的「更多」菜单。

**12 月 29 日取数与费用补充**　[应用取数、模型调用与回执](information-costs.md)列出后台和网页改动、按需天气、相同检索复用、联网型号推荐规则、付费边界和复测命令。此前的验收记录和已生成的包没有包含这次增量。后续请用最新工作树重新构建并验收。

基于 Claude 的 `claude/snow-2.1.0-ui` 工作树，在 `8e9ebe8b` 及未提交的界面改动上接续。核对增量使用 `App/runtime/ui-acceptance-2.1.0/tree.txt` 指向的树。保留原有历史、预览与资料。没有提交、推送、生产操作或购买服务。12 月 29 日已补跑本地功能、旧内核与浏览器回放，并留存合成界面截图。Claude / Opus 接续跨端视觉与交互，由总控在界面定稿后复验。候选批准与发布仍需负责人单独决定。

**12 月 29 日补充**　请先看[本轮逐项改动](changes-1229.md)、[审核中心](review-access.md)、[旧动态保护](legacy-heim.md)及[启用检查](activation-readiness.md)。本稿后续的 12 月 28 日数据保留用于追溯。外观认知按负责人最新要求暂时搁置，本轮不审阅、不启用，也不作为交付前置条件。

## 一、入口与会话

**首页延迟加载**　首次渲染后到达的圈子模块只往原有 `.home-side` 末尾插入一次摘要。`.terminal-links` 现在在它后面的 `.home-foot` 里。不要因摘要就绪替换正在接受键盘焦点的控件，保留教程定位、无障碍说明、已打开的手势与阅读位置。

- 首页仅增加 `.circle-home`，挂在 `.home-side`，没有改左右比例、按钮、字号、颜色或动效。首页只展示当值的一位角色，摘要用文字。界面的 `startCircles(host)` 在首屏安定后才安装，`renderHome` 的签名含挂载点就绪状态，否则同内容重绘会漏掉刚到的入口。
- `.circle-summary[data-circle=heim|world]` 各有 `.circle-summary-status`、`.circle-excerpts`，每条 `.circle-excerpt` 含作者、标题或首行和时间。访客显示登录引导，禁用的圈子不创建按钮。首页可见且空闲后各自读取 `feed {limit:3}`，失败仍能进页。已读只在当前账号的本地偏好里分圈存最近 12 个帖子编号。新动态排除自己的内容，通知未读数独立计算。离开首页、会话失效、切换、退出、页面隐藏时撤销读取并清掉摘要。
- 独立路由 `#circles/heim`、`#circles/world` 复用全屏容器，底栏归首页，设置与桌面侧栏均无圈子。旧 `#page/heim`、`#page/world` 原位替换，切圈也替换当前历史项，返回可回到进圈之前。关闭世界圈时旧链接落到海姆圈，两者均关则回首页。
- `showCircles` 挂 `.pbody.circle-page`。标题行 `.circle-heading` 包括回到首页、标题、`.circle-switch`。内容 `.circle-content` 下，访客或注销冷静期为 `.circle-guest`，确认有效的会话才挂 `.circle[data-circle]`。跳转和退出销毁旧弹窗、草稿与客户端，浏览器恢复时重新验证已登录会话。
- `mountCircle` 内保留 `.circle-intro`、`.circle-controls`、`.circle-tabs`、`.circle-status`、`.circle-feed`、`.circle-sheet`。加载用 `.loader` 和 `aria-busy`，失败可重新加载，空列表用既有空态组件，提交错误在当前弹窗 `.circle-warning` 内保留。两圈都只收文字，未新增图片接口与网关路径。

## 二、海姆圈

### 升级前的旧动态

海姆圈新增「旧动态」标签，使用 `legacy_only=true` 单独列出待收藏旧角色帖，包括已满 30 天的存量。列表与详情保留 `.circle-legacy`、`.circle-legacy-note` 及截止时间提示。请覆盖未计时、已计时、已收藏、空列表、过期和取消收藏会立即删除的确认态。后台维护和首次访问均不触发倒计时。最终到期时间取发布满七天和统一收藏期结束的较晚者。玩家自发帖仍按 30 天，不能收藏。字段和迁移见[接口](heim-circle.md)及[操作与公告](legacy-heim.md)。加载或保存时会同步锁定当前列表、详情和行内操作，结束后恢复。

### 玩家界面和状态

- [圈子主视图](../../public_frontend/ui/circles.js)用 `.circle-feed` 展示 `.circle-post` 和 `.circle-comment`。头像、作者、时间在 `.byline`。角色标记 `.circle-ai`，赞名 `.circle-likes`，最近三条评论 `.circle-recent`，引用 `.circle-reply`，原地操作 `.circle-actions`。详情带全量可见评论。角色帖有 `.circle-favorite[aria-pressed]` 按钮和 `.circle-saved` 状态，自己发的帖只有赞和评论等常规操作。列表上方 `.circle-tabs` 有「我的收藏」。取消已满七天的收藏有不可撤销提示。滚动离开顶部、已翻页或打开对话框时，有更新先提示刷新。未读只算针对玩家的评论、回复和合并赞。角色新帖仅更新首页新动态标记，无系统推送。
- [自动互动](../../public_frontend/ui/heim-auto.js)的 `startAuto(host)` 每个文档一份。首屏结束后按开关加载，未登录不执行账号请求。用 `mountAuto` 挂 `.heim-auto`，`data-state` 分 `loading`、`off`、`on`、`generating`、`limit`、`failed`。关闭状态可去接线或打开确认页。线路、型号、前台或托管、两组用量和停止按钮在 `.heim-auto-actions` 附近。失败和停止提示在 `.heim-stop`。手动容量错误保留原稿。
- 授权框 `.heim-approval`、可选 `.heim-background` 都不预勾。默认按季节模拟天气。启用真实天气时用 `select[aria-label="天气城市"]` 自愿选城，清空恢复模拟。同一个选择也在「设置 → 聊天 → 海姆圈」，没开启自动互动时选的城市先存在本机，开启时带上。更换线路、型号、账号或失效要重新确认。停用请求失败时本机保留当前账号的暂停标记，重载也先查状态，不自动发起付费请求。其他设备和托管后台可能仍在执行，须等服务端确认停用。已发请求仍可能收费。
- 单次邀请 `.circle-invites` 沿用 `heim-v1` 和原回执。新授权 `heim-auto-v1` 独立于单次邀请和来信。用量页 `autoUsage` 的 `.heim-usage .heim-receipts .heim-receipt` 读取本人自动账本，含其他设备与托管执行结果。前台已知用量仍走本地用量记录。不要把两处数字相加。等待、失败、已完成和结果不明分别显示。结果不明可能已收费，禁止再发原任务。
- [天气来源](../../public_frontend/ui/circle-weather.js)的 `.heim-attribution` 只在「设置 → 隐私与关于」末尾显示。海姆圈开放期间一直保留，关掉天气开关后历史动态仍有署名。链接不传来路。

### 接口增量和兼容

用同源 `POST /public/v2/heim` 加下表路径，JSON 请求，带当前 `X-Snow-Record-Session`。手动邀请和旧字段不变。只有本账号与角色参与。禁止向模型提供聊天、其他账号或世界圈数据。详见[完整接口表](heim-circle.md)。

|路径|请求、返回及注意事项|
|---|---|
|`/feed`|可选 `recent_comments: true`，每帖给最近至多三条 `recent_comments`，保留 `liked_by`、`comment_count`。新增 `favorites_only: true` 单独翻收藏。根帖含 `favorite` 和 `expires_ms`，收藏的 `expires_ms` 为 `null`。普通列表不返回满 30 天的收藏。按计划时间和序号倒序，删除游标帖后边界仍可保留 7 天。补入已读页的内容刷新首屏可见|
|`/favorite`|只接受 `post_id` 和布尔值 `favorite`。收藏和取消均按目标状态执行。成功返回 `deleted: false, post`，满 7 天取消会立即级联删除并返回 `deleted: true, post: null`。玩家帖返回 409 `heim_favorite_unavailable`|
|`/notifications`、`/read`|通知带根帖 `expires_ms`。目标是玩家才通知。多位角色赞同一内容时只留一条，并给 `liked_by`。旧通知仍可读，一次标记 1 至 100 条|
|`/post`、`/comment`、`/delete`|手动正文 1 至 1,000 字，评论 1 至 400 字。授权后发言入队，删除目标级联取消未执行任务。已出站的请求只核账，不复活动态|
|`/auto/status`|空对象。返回 `enabled, hosted, background, worker_available, provider, model, offset, quiet_start, quiet_end, city, stopped_reason, nonce, today, server_ms, next_ms, unread, activity_seq`。`activity_seq` 随自动内容变化，其他设备或托管先完成也能在状态核对时刷新。未开启时的确认凭据有效 5 分钟，绑定账号、会话及授权状态|
|`/auto/enable`|显式同意 `accepted_cost_notice: true`、`notice_version: heim-auto-v1`、`nonce`、`background`，当前 `provider/model/credential`、订阅可含 `reasoning_effort`，加下行设置。设备线路不托管，后台还需独立勾选和新鲜心跳|
|`/auto/settings`、`/auto/disable`|设置含 `offset`（−720 至 840 分钟）、`quiet_start/quiet_end`（0 至 1,439，相同时关闭）、`city`（空字符串恢复模拟，更新时省略保留原值）。停用传空对象，撤销全账号授权和队列。两者均返回新状态|
|`/auto/tick`|仅提交当前线路。返回自动状态、`changed` 和可空 `receipt`。每次至多一位角色生成一条，规则赞不收费。没有任务到期时前台只核对状态|
|`/auto/usage`、`/receipt`|用量用 `before?,limit?`，返回 `items,next_before,unread,today`，无正文。原回执仍按 `request_id`，自动调用新增 `automatic` 和 `usage.automatic`。今天两组分别用 `own_used/own_limit` 与 `player_used/player_limit`|

- 422 包括 `heim_auto_consent_required`、`heim_city_invalid`。409 包括 `heim_auto_consent_changed`、`heim_auto_not_enabled`、`line_expired`、`heim_posts_full`、`heim_comments_full`。503 `heim_auto_worker_unavailable` 可改仅前台重新确认。会话、目标、频率和幂等冲突继续沿用原错误。
- 停止原因包括 `line_expired`、`heim_auto_line_changed`、`provider_quota_exhausted`、`heim_auto_failures`。线路失效、余额不足立即停，连续失败三次停。终态错误包括 `heim_result_unknown`、`heim_provider_rejected`、`heim_output_rejected`。一次请求只调用一次，三分钟未决转 `uncertain`，不自动重发。

### 默认数值和内容依据

[集中配置](../../backend/snow_app/heim_circle/plan_rules.py)与[排期算法](../../backend/snow_app/heim_circle/plan.py)分开。账号加当地日期固定抽取，计划不存正文，未授权前的时段不补。首次同意和设置时使用本地时差，页面开着时跟随免打扰和偏移变化。托管期间仍沿用最近提交的偏移。更换时区或长时间离线跨夏令时后建议复核。

|项目|默认行为|
|---|---|
|主动动态|每个账号每天从 22 位中抽 6 位不同角色，每人 1 帖。按当地 24 小时的 1,416 个非整点分钟随机取六个不同时间，不设最小间隔。寿星优先，其余优先休息满两个完整自然日。人数不足按休息时间补足。节日与周末均不加量。为当天待发帖预留次数，仅实际领取才占用额度|
|角色动态下|首层 0 至 4 条依次 20%、30%、25%、15%、10%。作者以 50% 概率回复，否则另一位 20% 接话。作者回后原评论者 25% 再回一句即止。角色文字最多 8 条，另计回应玩家|
|角色时间|首条 3 至 60 分钟，其余 6 小时以内。接话在上一句后 2 至 60 分钟。免打扰只限制即时提醒。互动、计费、未读、按时发帖照常进行|
|赞|角色动态 2 至 9 位，玩家动态 3 至 9 位，评论 0 至 2 位。60% 在一小时内，其余在六小时内。角色间点赞不进玩家通知|
|玩家发言|发帖时 1 至 3 位评论，概率 25%、45%、30%，互评链最多 5 条。评论优先回复对象、再作者或已有参与者，30% 机会再来一位。等待窗口 2 至 10、10 至 45、45 至 120 分钟，概率 30%、45%、25%。同帖等待同一角色期间的追问合并，保留较早截止时间|
|选人|优先明确点名。按日程同一公共地点、已核实关系、其余取 8、4、1 权重，最近互动乘 0.35。只认群聊同源 `graph_edges` 中 `verified` 的角色边。点名超过文字槽位时先补赞，超过全部槽位时不突破硬上限|
|调用与补做|普通日与节日或生日的自动调用总上限为节省 10/10、标准 22/26、活跃 46/54。达到各自分项上限后只赞。共同计入每小时 120、每天 600 次聊天限额。补做按欠玩家、动态、互评和赞的顺序，一批最多 8 项。超量非玩家任务作废，欠玩家的保留，至少一分钟后再补。连续 3 天未开停止新排期。离线、停用、额度、删除和拒绝输出都可能影响最晚实际送达时间|
|容量|未收藏自动帖最多 200 条，手动和单次邀请合计 500 条，收藏不占这两组容量。每帖最多 100 条评论。每 24 小时手动发帖 100、评论 400、单次邀请 20，自动不挤占这 20 次。同账号海姆付费生成同时至多一笔|
|保留|普通列表滚动 30 天。未收藏角色帖满 7 天删除，赞和评论不延长。玩家自己的动态不可收藏，满 30 天删除。已收藏角色帖永久保留，满 30 天后从「我的收藏」和详情查看。回复、赞和通知都随根帖，手动删除及清除账号仍然有效|

时间均以原始发布时间和服务端时间为准，每天按 24 小时滚动。客户端使用 `server_ms` 与 `expires_ms`，在页面恢复时复核。到期立即限制访问，主库按批清理，去重和费用记录独立保留。超过 30 天的收藏只有作为当前互动目标才可附给模型。时间线和收藏列表不能共用游标。

日程、爱好心情、身边人、天气权重 40/25/20/15，节日专帖最多一半，每天至多一条专门谈天气。提示使用当日时间、季节、节日节气、寿星、活动、同地点角色和审阅过的语气，取圈内最近 10 条、本人 5 条、当前帖与最近 8 条评论及定向目标。一至三句，约三成用短句。普通日程、爱好或同地点话题中选一条加入季节日常，优先节气，其次为立春、立夏、立秋、立冬前后七天的换季情景。输出经原公开内容检查、角色边界、重复度和可用私有词表检查，失败直接丢弃。圣诞使用星祈节。

合成输入按 22 位角色各一次动态、首评、定向回复，共 66 份，平均 **1,688.6 个 Unicode 字符，4,019.5 个 UTF-8 字节**，分项平均 1,468.8、1,782.0、1,815.0 字符。只统计生成前系统和用户文本。实际计费词元随线路变化，运行时看回执与服务商账单。[输入方法与逐项解释](heim-content.md)。

4,000 个普通日试算合计排了 24,000 帖。四个连续六小时段从零点起为 5,943、5,893、6,067、6,097 条。只看时每天平均 15.77 次模型调用。每天发 1 帖、4 条留言并考虑追问合并时平均 22.93 次，回应等待中位数 21 分钟，最长计划等待 120 分钟。首次授权当天跳过已过去的时段。这是排期样本，断线、额度、内容驳回等仍可能导致实际数量或到账时间不同。详见[试算与限制](heim-content.md)。

### 天气和署名

**默认是海姆基地的模拟天气。** 未选城市时，用本地账号和计划日期作固定种子，从对应季节的五种基地天气中抽一种。当天同一账号的角色使用同一场景，跨设备、刷新和事后补做不重抽。账号只在本地计算，模拟不读取地区、不用任何天气接口，也不声称是现实观测。模型会收到「海姆基地模拟」标记及使用限制，输出检查会拒绝明显的实况、预警和关于玩家所在地的断言。

`PUBLIC_WEATHER_V1` 只控制可选的真实天气，默认关闭。启用开关且玩家主动选择列表中的城市后，才查天气服务。选了城市但开关关闭、城市无效、查询失败且没有可用旧数据时，不提供天气，不代入模拟场景。玩家主动清空城市就恢复模拟。以下服务条款及署名要求适用于真实天气。

2026-12-28 查阅 Open-Meteo 官方资料。当前 [站点条款第 2.1 条](../../public_frontend/ui/legal.js)把小吉终端定义为非商业同人应用。**仅在运营方确认站点持续非商业、无本站收费订阅与广告，且能满足署名和用量要求时开启。** 负责人 2026-12-29 决定上线时打开。 [免费服务条款](https://open-meteo.com/en/terms)允许此类网站使用，不承诺可用性。若条件改变或额度不足，保留 `PUBLIC_WEATHER_V1=false`，另行核实授权。本次没有注册、购买或调用真实天气接口。

- [天气实现](../../backend/snow_app/heim_circle/weather.py)只接受固定列表的 48 个城市或空值。不采集设备定位，不从网络地址猜测。请求目标固定为 Open-Meteo 的 [Forecast API](https://open-meteo.com/en/docs)，唯一随城市变化的是公共中心点的近似经纬度（保留一位小数）。不转发玩家 IP、Cookie、请求头、账号和正文。若服务端配置了 `HTTPS_PROXY`，显式复用该出口做 TLS 连接，不采用浏览器代理、来路请求头或重定向。天气服务会收到本站出口连接及城市对应的坐标。模型只看到本地映射的天气现象和取整摄氏温度。
- 使用 `current=weather_code,temperature_2m`，有效时间读取 Unix 秒。供应商提供的是数值天气模型的当前条件估计，可能与实际街区存在差异。每个进程按城市合并并发查询，缓存 3 小时。查询失败后 30 分钟内不再请求该城市，可继续用有效的旧结果。按观测有效时间超过 6 小时、晚于任务计划时刻、任务落后当前时间超过 6 小时或响应异常时不用对应天气。
- [官方用量页](https://open-meteo.com/en/pricing)列出免费档每分钟 600 次、每小时 5,000 次、每日 10,000 次、每月 300,000 次。按条款保留余量，服务方可按应用或出口限流。48 个城市连续活跃、缓存稳定时，每进程每天至多约 384 次。持续失败且每次都在冷却后立刻重查时，约 2,304 次。进程重启会重置缓存，网页服务、后台 worker 和共享出口的其他使用方合计核算。本实现没有跨进程统一配额。
- 按[官方署名要求](https://open-meteo.com/en/licence)和 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)，在使用天气资料的位置附近保留可点击的来源、许可与改写说明，不暗示供应商背书。建议文案为「天气资料由 [Open-Meteo](https://open-meteo.com/) 提供（[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)，已转为中文描述并用于生成内容）」。2026-12-29 负责人要求署名不写在首页、动态和选城市的地方，现在只放在「设置 → 隐私与关于」末尾。网页不直接展示天气数据，只把它转成描述写进动态。开启真实天气前，请再核对一次这个位置是否满足官方要求。

## 三、世界圈文字广场和私有审核（旧模式存档）

### 玩家界面与状态

- 仅有登录玩家互动。沿用 `mountCircle`，由 [worldForum](../../public_frontend/ui/world-forum.js) 处理发言授权、禁言和不通过提示。无昵称可浏览。设置入口 `.circle-profile`，帖子列表 `.world-subject`、摘要、`.circle-id`、`.circle-owner`、时间、评论数和赞数。详情展示全文和 `.world-floor`。回复目标 `.circle-reply`。没有分区、私信、图片或模型入口。
- `.world-policy[data-state]` 有 `review`（待确认）、`accepted`、`muted`、`unavailable`。规则链接 `.world-rules-link`，全文 `.world-rules`，未预勾选 `.world-agreement`，确认后继续原来的操作。昵称、标题 `.world-title`、正文和评论各自保留 `.world-guidance`。被拦时在 `.circle-sheet .circle-warning` 提示类别或求助渠道，原稿留在当前弹窗，切号即丢弃。
- 互动页 `.circle-notice[data-read]` 和 `.circle-dot`，屏蔽页 `.circle-block`。处理回执 `.circle-case` 和 `.world-decision`，由 `sanctionText` 区分已删除、警告次数、禁言原因和期限、解禁、申诉中与撤销。禁言提示 `.world-muted`，可申诉时显示入口。帖子到期按服务端时钟移除，已处罚的案件保留独立回执。满额、限流和网络故障沿用状态栏或弹窗错误提示。

### 接口增量

所有玩家接口使用同源 `POST /public/v2/world` 加下表路径和 `X-Snow-Record-Session`。返回 `me, unread, server_ms`，未建公开身份时 `me=null`。分页默认 20，范围 1 至 30，按各自的 `next_before` 取下一页。旧接口字段、无标题帖和请求回执兼容。完整限制见[接口表](world-circle.md)。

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

- 屏蔽后双方都看不到彼此的动态、评论、点赞或相应通知。回复链中任一上级不可见时，整条下级分支也隐藏。计数、详情、互动和标记已读使用相同规则。解除后仍存在的内容可恢复显示。第三位玩家按自己的屏蔽关系浏览。
- 作者可以按已有 ID 删除自己未到期的内容，包括被隐藏的内容。删除帖子或评论会清除对应正文、下级回复、关联赞、通知、举报说明和原案件。删除帖子也会清除标题。独立的发布回执、已生效的警告和禁言及其加密处理记录仍保留，删除上级内容也不会绕过处罚或丧失申诉权。注销冷静期内隐藏该账号的内容和互动，恢复账号可重现尚未到期的内容。注销到期后由数据库级联清除该公开身份及相关记录。
- `reason` 保留 `spam`、`abuse`、`privacy`、`other`，增加 `politics`（涉政）、`sexual`（色情低俗）、`illegal`（暴力或违法）。只能举报当前可见的他人帖子或评论。同一玩家重复提交相同举报返回原回执。不同玩家对同一条目的待审举报合并成一个案件，各自保留分类。举报本身不会自动下架。
- `/cases` 返回 `case_id`、`role`、`post_id`、`comment_id`、`reason`、`created_ms`、`status`、`can_appeal`。举报人 `reporter` 只看到自己的分类及进度。作者 `author` 从下架起看到处置，并可见 `penalty`、处罚时的 `violation_count`、`until_ms`、`lifted` 和 `deleted`。双方都看不到举报人身份、他人的说明或后台备注。作者仅在 `can_appeal` 为真时可提交一次申诉。相同申诉重复提交无副作用。
- `/feed`、`/rules`、`/accept` 的 `violation_count` 为本人的累计有效违规次数。每次警告或禁言只计一次，禁言到期或单独解禁仍计数，复核撤销后不计。`mute` 为 `null` 或 `{case_id,reason,until_ms,can_appeal}`。永久禁言的 `until_ms` 为 `null`。多个案件并存时优先显示永久禁言，其余按最迟结束时间显示，单独解除一个案件不会解除其他案件的禁言。

- 根帖、通知及仍有原文的案件增加 `expires_ms`。满 30 天停止读取和互动。待审举报随原文清除，已处罚案件的 `deleted=true, expires_ms=null`，已提交的申诉仍能复核。不得以新评论、原请求重放、申诉或恢复账号延长保留期。
- 全文和版本只放在 [rules.py](../../backend/snow_app/world_circle/rules.py)，当前 `world-rules-1`。首次发言前与版本变更后重新确认。保存首次 `rules.accepted_ms`。服务端再次检查当前版本、禁言、词表、昵称、标题和正文。

| 状态 | 接口反应 |
| --- | --- |
| 未确认、旧版或未同意 | 409 `world_rules_required`，重读 `/rules` |
| 正式词表缺失、不可读、内容或摘要无效，或没有有效的在任审核授权 | 503 `world_filter_unavailable`，禁止写入新发言 |
| 普通命中 | 422 `world_content_rejected`，`detail.category` 只给中文类别，不回显命中词 |
| 自伤相关命中 | 422 `world_support`，显示 `detail.message` 的支持性提示，未公开、不记违规 |
| 已禁言 | 403 `world_muted`，`detail.mute` 与列表相同，包含原因和期限 |

求助提示依据[世界卫生组织中文问答](https://www.who.int/zh/news-room/questions-and-answers/item/suicide)核对，核对日为 2026-12-28。有眼前危险时请联系当地急救中心，请信任的人陪伴，也可向医生或心理健康专业人员求助。不会按 IP 推测地区，不向求助机构或其他第三方发送内容。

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

### 过滤资料与启用限制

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

### 私有管理端

正式审核使用[独立的账号审核授权和私有审核台](review-access.md)。在 App 侧仅验证本人并发放一次性凭证。管理页面、案件和处置接口只存在于单独的回环服务。页面隐藏时遮住列表，恢复时核验权限。12 秒无响应将中止私有请求，核验失败清空案件。禁止自动重发处置。既有反馈管理员令牌仅保留给原用途。普通合成演示使用独立的开发令牌及临时数据库，不能代表正式授权。

1. 迁移至 `20261230_0030`。核对在任管理员，单独授予世界圈管理资格。生产默认不开。当前未核验、未写入任何正式账号。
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

### 提醒邮件

每条新举报或新申诉在同一笔事务中写入一次 `acct_world_email_outbox`。重复提交不会重复入队。仅包含随机投递号、事件类型、尝试次数和下次尝试时间。沿用 `backend.snow_app.feedback_worker` 及其反馈邮箱配置。上线前需确认 `PUBLIC_FEEDBACK_EMAIL_TO` 为负责人指定的管理邮箱，并核对发件人与 SMTP 配置。配置不全时不发，事件留在队列中。

工作进程每轮最多领取 10 条，轮次间等待 30 秒。领取后保留 120 秒，失败从 60 秒开始退避，最长 1 小时，成功即删。邮件只提醒有新举报或新申诉，不含昵称、案件号、帖子、举报说明、申诉、处置原因或令牌。邮件角色新增权限仅限此队列的读取、删除与更新尝试次数和下次领取时间。若 SMTP 已收信而进程在删除前中断，恢复后可能重复收到同一投递号的提醒。

## 四、运行、迁移和回退

### 能力开关

[服务设置](../../backend/snow_app/config.py)、[公开 API](../../backend/snow_app/heim_circle/routes.py)、[部署白名单](../../ops/deploy.sh)、[候选参数](../../ops/candidate-flags/2.1.0.env)和[候选核对](../../scripts/prepare_candidate_210.py)已同步。下表以具备账号功能的候选为准。服务端判定为准，页面不得绕过关闭状态。

|环境变量|服务默认 / 本地候选|公开能力或用途|
|---|---|---|
|`PUBLIC_HEIM_CIRCLE_V1`|开 / 开|`heim_circle.enabled`，旧单次邀请仍为 `notice_version=heim-v1`|
|`PUBLIC_HEIM_AUTO_V1`|关 / 关|`heim_circle.auto_enabled`，启用时 `auto_notice_version=heim-auto-v1`|
|`PUBLIC_HEIM_AUTO_WORKER_V1`|关 / 关|`heim_circle.worker_enabled`，实际授权还要核对 `worker_available`|
|`PUBLIC_WEATHER_V1`|关 / 开|`heim_circle.weather_enabled` 与 `cities`，只控制真实城市资料。模拟不依赖此开关|
|`PUBLIC_WORLD_CIRCLE_V1`|关 / 关|`world_circle.enabled`，私有管理服务也需独立配置|
|`PUBLIC_WORLD_REVIEW_V1`|关 / 关|与世界圈同启时声明 `world_circle.review_enabled`，在任审核资格仍单独校验|
|`PUBLIC_WORLD_FILTER_SHA256`|空 / 不下发|正式词表的获批原字节摘要，私有配置提供。当前无获准的正式词表|
|`PUBLIC_WORLD_FILTER_PATH`|空 / 不下发|私有文件路径，不能出现在公开配置、候选开关文件或公开包内。正式部署需审查 API 和使用本地过滤的托管进程只读挂载|

`GET /public/v1/config` 缺新增字段时隐藏相应入口。开关均不改动来信授权、聊天额度、模型能力校验或聊天识图。旧协议聊天和场景请求保持原字段，`wornLook(characterId)` 只在 v2 封装中出现。

### 数据库

|版本|只扩展，旧表数据与字段不变|
|---|---|
|`20261226_0024`|接手时的候选基线。保留原有海姆 `0022`、世界 `0023` 和既有公开接口|
|[`20261228_0025`](../../migrations/versions/20261228_0025_heim_auto.py)|海姆 `acct_heim_auto` 授权、`acct_heim_schedule` 待办、`acct_heim_auto_call` 账本关联、`acct_heim_auto_post` 自动帖标志和 `acct_heim_page` 分页边界|
|[`20261228_0026`](../../migrations/versions/20261228_0026_world_forum.py)|世界 `acct_world_acceptance` 规则确认、`acct_world_title` 标题、`acct_world_category` 与 `acct_world_report_category` 新分类、`acct_world_penalty` 独立处置和 `acct_world_email_outbox` 邮件提醒。旧分类保留 `other`|
|[`20261228_0027`](../../migrations/versions/20261228_0027_circle_retention.py)|`acct_heim_favorite` 收藏、`acct_heim_player_post` 非自动根帖作者类型和两个圈子的到期索引。补识别旧数据时按密文确认角色或玩家，不能把未标记的旧玩家帖当成角色帖|
|[`20261229_0028`](../../migrations/versions/20261229_0028_heim_grace.py)|`acct_heim_legacy_post` 记录升级前保留对象，`acct_heim_grace` 记录统一保护期起点。迁移不启动计时|
|[`20261229_0029`](../../migrations/versions/20261229_0029_world_review.py)|`acct_world_reviewer` 绑定现任独立审核资格，`acct_world_review_access` 存放单次领取与使用状态摘要|

- 现有账号维护每 15 分钟执行，每圈每轮最多 8 批，每批最多 100 个根帖。PostgreSQL 跳过被锁记录。海姆另在读取时按账号检查，世界圈在查询、互动和回执重放前检查。账号维护开启且迁移到位后，**即使入口关闭也会按到期策略清理**。只在合成库测过。本次没有对任何现有玩家数据执行清理。
- 上线前先确认旧帖年龄分布、用户告知和备份恢复。旧客户端或老版本应用不会执行全部新规则。回退应用时先停托管进程，关闭自动执行及世界圈和私有审核入口，保留扩展表、密钥环、回执、失败状态与必要备份。不能用回退恢复已删除或过期帖子。不要在旧版重新开放世界圈写入。
- 详细增量见[海姆接口](heim-circle.md)和[世界接口](world-circle.md)。只更新了[隐私草稿](privacy-changes.md)，公开法律页仍是原版本，需发布前人工审阅。

### 托管执行

后台执行必须同时开启账号、海姆圈、`PUBLIC_HEIM_AUTO_V1` 和 `PUBLIC_HEIM_AUTO_WORKER_V1`。上述两个新增开关和独立的 `PUBLIC_WEATHER_V1` 均默认关闭。后台程序与网页使用相同数据库、账号密钥、数据版本和启用线路。只支持已同意密钥托管且仍有效的账号线路，还须在自动确认页另选后台。订阅和仅本机凭据不可托管。使用原会话与当前线路校验，不需要来信开关、来信授权或通知权限。

```text
python -m backend.snow_app.heim_circle.worker --check
python -m backend.snow_app.heim_circle.worker
```

`--check` 只检查设置和表，不发心跳、不执行任务。正式进程没有监听端口，每 15 秒发一次独立心跳，45 秒未更新便不接受新的后台授权。用 PostgreSQL 的 `FOR UPDATE SKIP LOCKED` 领取账号并做短期占用，每次最多提交一条文字。单次运行参数 `--once` **会实际消费一个到期账号的任务，可能收费**，不能用于探活。收到停止信号后等待当前操作结束。关闭后台需要停掉所有该进程实例，并关闭相应开关。回退应用前先停后台，保留数据库新增表。

托管进程由部署方按同一候选版本独立管理。本次未修改共享基础设施、添置密钥或启用常驻服务。停用需先确认托管实例已停并保留未决回执。告警、备份和磁盘门槛见[容量评估](storage-evaluation.md)，[原始测量](circle-storage-results.json)为本机合成汇总，不含正文。只读核实命令列在评估末尾，本轮未连接服务器。

## 五、在本机验看

在该工作树的 `App` 目录、已有开发和测试依赖的环境中运行一条命令。

```powershell
python -B -m scripts.preview_circles
```

未激活虚拟环境时，使用装有本项目依赖的 Python 3.12 解释器执行相同命令。

1. 终端打印两个不同的随机本机回环地址。只访问打印的地址。启动器避开交接单保留端口。使用临时数据库、合成账号、假线路、固定天气和假词表。不要填真实资料、密钥或访问生产。按 `Ctrl+C` 正常退出，临时演示数据随之清除。
2. 首页打开圈子。默认玩家尚未确认规则。世界圈有「手账的第一页」和另一位玩家的回复。选择「收到警告」进入处理回执，选「禁言中」检查提示。首次改名、发言应先主动确认规则。私有审核页的临时令牌已预填，点「打开审核队列」，从待处理切到申诉复核。正式端不预填任何令牌。
3. 回到「平日」，选海姆圈，打开并确认演示线路。「本机演示」可切换平日、下雨、角色生日和星祈节，各有独立账号与时钟。首次进入每个场景都需单独确认。「下一项」到下一个任务，「至多一小时」走到下个任务或一小时后，「看完今天」连续执行，可暂停。保持页面可见。演示从当地零点开始，节日、下雨和生日场景把对应题目排在首位，便于检查。
4. 可自己发帖、点赞和评论。自己的动态没有收藏按钮。收藏角色帖后切到「我的收藏」。等候回应可用演示时钟推进。演示只用于交互检查，跨周和跨月边界由合成时钟与 PostgreSQL 验证。

### 单独验证账号审核

在相同环境运行 `python -B -m scripts.preview_circles --reviewer`。在私有终端设置一次性的合成密码，8 至 128 字，不要输入真实密码。按提示分别打开玩家页和私有台。手机进入「我的」，电脑进入「账号与记录」，选择「审核中心」，再点「验证身份并获取凭证」和「邮箱密码」。把一次性凭证填到私有页，打开合成举报列表。返回账号页锁定后再刷新私有台，案件应被清空。状态和样式说明见[独立审核说明](review-access.md)。

这个模式只使用临时的在任审核员，审核计时随真实经过时间前进，禁用拨时钟和切换场景。普通演示与审核演示分别启动，二者的账号、数据和授权不互通。都禁止使用真实账号或资料。

## 六、分档与例句

以下内容由 **AI（Codex）撰写**，供负责人确认。未用玩家线路生成，未经过人工批准，也不会直接用作角色回复。[内容依据与排期参数](heim-content.md)附输入长度与测试方法。

参考[已有角色语气指引](../../backend/snow_app/conversation_style.py)、[角色日常活动及逐项依据](../snow-character-activities.md)和[模拟日程](../../backend/snow_app/mvp_policy.py)。把爱主动展示、分享新发现的角色放在「爱发」，重观察、习惯先做再说的放在「很少」，其余放在「偶尔」。这些是产品拟定的发帖偏好。角色本人没有经过核实的发帖频率。

[配置中的 TIERS](../../backend/snow_app/heim_circle/plan_rules.py) 只影响主动发帖的抽取权重，评论和点赞另行选人。

| 档位 | 权重 | 角色 |
| --- | ---: | --- |
| 爱发 | 4 | 伊切尔、卜卜、妮塔、芙提雅、芬妮、苔丝 |
| 偶尔 | 2 | 克罗瑞娜、凯茜娅、安卡希雅、恩雅、晴、猫汐尔、米娅、肴、茉莉安、薇蒂雅 |
| 很少 | 1 | 奈莉德、琴诺、瑟瑞斯、胧嫣、辰星、里芙 |

每两行配成一组。右侧的示例评论回应组内另一人的动态，实际产品不会固定配对。

| 角色 | 示例动态 | 评论对象 | 示例评论 |
| --- | --- | --- | --- |
| 伊切尔 | 秋千荡到最高的时候，地上就只剩两个小小的鞋影了。好像会飞！ | 卜卜 | 我想看小鹿低头吃草的样子。耳朵也会动吗？ |
| 卜卜 | 皮影小鹿的新耳朵一拉就动。咦，怎么还有一只在打转？ | 伊切尔 | 下次留意一下，鞋影先落地还是你先落地？ |
| 妮塔 | 把兜都翻遍了，终于找着第二份半价的券。还好，今天才到期！ | 恩雅 | 边角那盘可别收走，最香的全在那儿了。 |
| 恩雅 | 饼干的边角也烤了一盘，出炉一看，倒像一群小熊挤在一起。 | 妮塔 | 两份口味可以不一样吗？那就不用在草莓和巧克力里选了。 |
| 芙提雅 | 给电子钟换了个提示音。现在的问题是，我总想再听一遍，根本停不下手里的活儿。 | 安卡希雅 | 等等，故意慢半拍也能过？这下我好奇它怎么算时间了。 |
| 安卡希雅 | 卡了三晚的关，今天慢半拍就过了。原来我才是那个多余的加速道具。 | 芙提雅 | 解锁隐藏功能，整点单曲循环。 |
| 芬妮 | 刚才照着窗户把帽檐压低了一点。嗯，这个角度，我自己都想多看两眼。 | 瑟瑞斯 | 照片偏了？我倒觉得这张最有气势。 |
| 瑟瑞斯 | 挑照片的时候留了一张拍歪的。画面边上，正好有一条金鱼跃出了水面。 | 芬妮 | 帽檐的影子刚好停在眉梢。这个角度合适。 |
| 苔丝 | 小道具藏得很妥当。唯一的破绽嘛……有只兔子一直盯着我的左袖口。 | 猫汐尔 | 要是让羽毛自己挑，它大概更喜欢没放砝码的那边吧？ |
| 猫汐尔 | 天秤两边各放一根羽毛。刚才连呼吸都能把结果改掉。 | 苔丝 | 兔子的鼻尖朝左，耳朵却朝右。两边都得检查。 |
| 凯茜娅 | 贝斯最后一个音拖得有点长。舍不得按住它，就这么让它响完了。 | 奈莉德 | 蓝色那一档，配一段慢拍应该很舒服。 |
| 奈莉德 | 把水族投影调暗了一格。水母游进那片蓝色时，边缘反而更亮了。 | 凯茜娅 | 我喜欢最后那一点轻轻的颤音，得安静下来才听得见。 |
| 克罗瑞娜 | 今天的茶点，我选了最薄的杏仁片。入口时那声轻响实在讨人喜欢。 | 胧嫣 | 第二泡配一片不加糖的杏仁饼，或许就很合适。 |
| 胧嫣 | 花茶续到第二回，甜味才慢慢透出来。倒值得为它多坐一会儿。 | 克罗瑞娜 | 这么薄，盛它的盘子也该轻巧些。 |
| 米娅 | 水果盘里多出了一只草莓小兔。留着它，想让这顿下午茶再长一点点。 | 琴诺 | 可以让小企鹅在中间坐一会儿吗？那条小围巾好可爱。 |
| 琴诺 | 试着给企鹅手偶系了一条小围巾。结打得有些歪，可我喜欢它这样。 | 米娅 | 小兔的耳朵是用苹果皮做的吗？颜色真好看。 |
| 晴 | 这盆花总算冒出第三片叶子了。早上那会儿还得凑近看，现在一眼就认得出。 | 肴 | 棉绳别压在盆底，沿着边搭上去就行。 |
| 肴 | 拿一截棉绳把水杯和花盆连起来了。要是管用，明早就能多赖五分钟。 | 晴 | 这长势，怕是连午休都省了。 |
| 茉莉安 | 旧电影票上的日期已经淡了，座位号却清清楚楚。第六排正中，我很满意。 | 薇蒂雅 | 那一秒的停顿若剪短一点，恐怕就没这么动人了。 |
| 薇蒂雅 | 电影里最让我在意的地方，是她推门前停住的那一秒。刚才又倒回去看了一遍。 | 茉莉安 | 连座位号都记得这么清楚，看来那场电影很合你的心意。 |
| 辰星 | 旧书页边有一点折痕。顺着折角翻开，恰好是我最喜欢的那一行。 | 里芙 | 左侧空出来的那一格，正好够转身。 |
| 里芙 | 把棋盘上的兵人往后移了一格。左边终于有路了。 | 辰星 | 那一页值得放一枚书签。 |

## 七、验收记录

### 12 月 29 日接续复验

本次以本地隔离工作树为准，起点为 `8e9ebe8b` 和接手时已存在的改动。本轮新增或继续修改 101 个路径，控制台操作、账号、帖子和故障注入均使用合成资料。没有接触真实账号、生产数据库或密钥，没有调用付费服务。工作树、暂存区和 HEAD 的区别见[改动明细](changes-1229.md)及本地交付目录中的 `工作树恢复核对.json`。本地回放不构成真机、人审或发布回执。

| 范围 | 结果 | 要点 |
| --- | --- | --- |
| Python 3.12 离线功能 | 2,718 通过，1 跳过 | 124 个测试文件。新旧账号、动态授权、存储与过滤、费用回查、离线预检、接口与流程等。Windows 无符号链接条件的锁测试跳过。按仓库离线范围排除 18 项 `runtime_data`，未接入真实运行资料。 |
| PostgreSQL 17.11 | 440 通过 | 31 个测试文件。临时实例上验证旧版、完整扩展至 0029、再由旧版读写，以及旧帖标记、统一起算、跨设备竞争、审核换任与受限角色。 |
| 发布与工作流契约 | 528 通过，3 跳过 | 27 个测试文件。Windows 不具备的链接、FIFO 或所有权条件留给 Linux。公开首页与隐私页、私测保护、内部路由及切换分支共 38 项含在其中，使用本机 Caddy 与 shell。 |
| 前端与运行库 | 552 通过 | 四套 Node 用例分别 125、38、21、368 项。TypeScript 检查、临时重建比对、语法和资源清单通过。移动端相关 JavaScript 不代替原生构建或签名。 |
| Chrome 本机 | 775 通过 | 96 个浏览器测试模块，覆盖首页、聊天、来信、播放、输入框、舞台、双圈、审核、恢复和装包入口等。 |
| Chromium 91 与 WebKit | 154 及 140 通过 | 前者用桌面旧内核，后者用 Windows WebKit 27.2。后者缺少原生 AudioContext，相关用例覆盖无音频降级。实际 WebView、iPhone 与外设仍要复核。 |
| 首屏与隔离打包 | 通过 | 192,483 / 192,594 字节，余 111 字节。网页与 API 为 2.1.0，公开隐私仍为 2.0.0。474 项清单、159 条指纹路径、150 个公开资源，未发现私有审核资源混入。临时标识仅用于核验，不可签发。 |
| 内容容量 | 完成合成测量 | 0029 下五种负载各 16 个账号，活动 90 天并观察至第 121 天。[容量评估](storage-evaluation.md)列出假设、归档与未测项目。 |
| 启用准备与夜检 | 仍有前置事项 | 离线预检按预期返回 1，正式审核、世界圈、海姆自动互动及托管、真实天气和后台来信均未开。两份工作流通过 actionlint 1.7.12，未使用外部 ShellCheck。用 12 月 26 日留存报告另核对旧版阻断、新版通过及 3 份无效输入拒绝，见[夜检跟进](nightly-followup.md)。未触发托管任务或实跑镜像扫描。 |

上述三组 Python 文件互不重叠，合计 3,686 通过、4 跳过。专项和复跑不累加。浏览器按引擎分别记录，同一场景会重复覆盖。已排除包含搁置内容的离线审核模块。汇总及逐文件结果在本地交付目录的 `汇总测试回执.json`。已保留依赖弃用提示。涉及的 70 个 Python 文件整体有 509 条 Ruff 提示，其中 461 条是行长。11 个全新 Python 文件及可从干净起点比对的变更行没有提示。接手时已有改动的 40 个 Python 文件无法逐行归因，未对这些文件批量改格式。

#### 有依据的断言调整和补测

- 来信和邀请测试刻意让页面使用旧身份。原用例把正确拒绝旧会话的响应计为异常。现在校验原请求的身份、具体 409 与 `record_session_changed`，并确认不会显示旧账号片段。没有全局屏蔽该状态。
- 语音测试此前可能把问候或上一轮完成标识当成当前结果。现等待实际目标角色和本轮网络响应，再核对播放顺序、失败与用量不明的处理。没有改变真实计费或增加重发。
- 延迟加载圈子摘要时曾替换首页控件，导致引导丢失焦点。固定加载时序复现后改为局部插入，验证引导锚点、键盘焦点、原滚动和点击意图。来信同意与前台同步竞争也有独立回归。
- 通过冻结合成请求验证审核台失联。12 秒后中断请求，核验失败及时清空，处置结果未知时不自动重发。另保留换号、撤权、会话到期与重复兑换测试。账号页收到失权事件会同步擦除未提交的密码及已发凭证，移除输入框，不等原生关闭事件。同一管理员在同一时刻撤权后再授权也不能兑换旧凭证。
- 面对面横屏时，编辑框失焦 420 毫秒后会撤去键盘布局，点翻页键可能把 12 页重排成 6 页。复现后在翻页按钮按下时保留编辑焦点，原生点击和方向键仍可用。用三档尺寸逐一停顿后翻页，另验小聚双草稿和桌面鼠标操作后的光标位置。10 张截图为本机合成场景，未保存可兑换凭证。
- 并行运行时曾有旧备份导入等待超时，原用例独立运行通过，起因未能确定。明确加入写入占用时的拒绝与无部分写入检查，单独在空闲状态完成两次导入。第二次需等新的成功提示，随后重新打开检查单聊、群聊、旧凭据、用量和去重。
- 较早一轮 WebKit 在多人场景出现尺寸观察器循环提示，独立重跑与本轮最终回放没有再出现。保留原有页面报错断言，真机继续观察。

尚未实测反馈者的中转线路、原机强制深色、真实移动音频与锁屏推送、实际天气供应、真实审核邮件、正式容量、远端镜像和商店签名。Google 仅做本地切换测试，随 2.1.0 一起审。正式账号既未查询也未授权。请按[上线条件](activation-readiness.md)和[旧帖保护](legacy-heim.md)分别处理，不能把本机合成账号的权限当成正式授权。

### 12 月 28 日历史记录

这部分为当时的快照。涉及迁移版本、浏览器回放、截图和隔离装包的进度，以上方最新复验为准。

2026-12-28，在交接指定的 Windows 工作树上使用临时账号和测试数据库。数量按每组最终一次相关回归算，重跑不另计。

|检查|结果|范围|
|---|---|---|
|Python 3.12.13 离线功能|176 通过|海姆与世界圈路由、授权、预算、重复领取、故障、补做、关停、跨设备时钟、季节、天气、期限、确认规则、私有过滤、禁言、申诉、邮件、账号维护、候选参数、拒绝混用版本和发布清单|
|本机 PostgreSQL 17.11|208 通过|七个双圈数据库套件、账号与同步、数据库集成、群聊迁移白名单与旧新旧。验证 0024 老应用、0025 至 0027 扩展、原应用再运行，含双设备竞争、锁、独立回执、已到期请求重放及最小邮件权限|
|容量测量|7 通过|指定本机独立 PostgreSQL 工具，确实重建临时实例。五档各 16 个账号，活动 90 天并观察至第 121 天。含归档和数据库清理，未跳过可选实测|
|Chrome 159 本机无头回放|24 通过|双圈、真实登录流程配合合成账号、首页布局、页面与弹窗、另一标签页退出、私有管理和一条命令预览。含角色不重复、城市选择、自己发帖不可收藏但可赞评、第八天取消收藏、其他设备已生成时不重复收费、关闭响应丢失以及原入口回退。另复跑审核单项覆盖页面持续打开跨过第 30 天时清屏|
|Node 圈子契约|11 通过|响应边界、会话、收藏、时钟、线路和用量格式|
|样式兼容静态断言|6 通过|已知旧内核样式风险，不代替真机回放|
|前端构建与资源|通过|TypeScript 类型检查、运行库与源文件重新打包结果逐字节一致、17 个变动 JS/MJS 语法、资源清单生成和 `--check`，149 个文件。首屏 **192,414 / 192,594 B，余 180 B**。原余量 341 B，新功能使用 161 B。继续将圈子逻辑放在按需加载模块里|
|临时静态包与运行时|通过|工作树副本用合成标识本地构建。472 项资源清单、158 条哈希路径、单一客户端入口、新模块、私有控制台文件及默认开关核验通过。接口与网页 2.1.0、迁移头 0027、公开隐私版本仍为 2.0.0。此检查不生成可发布凭据|
|代码与资料|通过|逐行比对交接树，当前增量没有引入 Ruff 错误。修改文件内原有 178 条未改行提示未顺带调整。49 个已跟踪文件通过 `git diff --check`，`ops/deploy.sh` 通过 `bash -n` 语法检查。全部 94 个文件另查冲突标记、尾随空格与 JSON，6 份文档共 278 处本地链接可解析|

入口测试的旧断言原先要求从设置的「动态」进入。这与首页双入口和一级页面冲突，现保留同等的登录、切号、侧栏、路由恢复和受众隔离检查，增加旧地址自动迁移。原来每次角色活动都增加未读的断言改为只有角色对玩家的回应及合并赞计数。原有分页、解密、账号清除和一次邀请恢复仍验证。迁移白名单仅向后追加明确的扩展版本。

尚未执行全仓检查、旧版 WebView 或 Safari 回放、跨系统真机与截图、真实模型、真实天气、真实投递、正式词表试用、线上磁盘测量和发布演练。依赖提交态的 `test_isolated_210_build_matches_api_assets_and_head_but_cannot_be_signed_as_current` 未运行，当前工作树未提交，使用上表的只读源副本核对。没有签名、推送或部署。自动化结果不代表人工审核或上线授权。

### 回归范围便查

以下为实际运行的 pytest 选择器，均从 App 目录启动。数据库套件仅在专属临时实例内运行。容量测量需单独设置 `SNOW_CIRCLE_STORAGE_PG_BIN` 指向测试工具目录。浏览器指定 `PROJECT_SNOW_PLAYWRIGHT_CHANNEL=chrome`。不要把生产数据库、密钥或个人记录放入测试环境。

<details>
<summary>展开离线、数据库和浏览器测试范围</summary>

```text
离线
tests/test_heim_auto.py
tests/test_heim_plan.py
tests/test_heim_receipt_closed.py
tests/test_heim_routes.py
tests/test_heim_store.py
tests/test_heim_topics.py
tests/test_heim_weather.py
tests/test_world_filter.py
tests/test_world_mail.py
tests/test_world_routes.py
tests/test_world_store.py
tests/test_candidate_210_contracts.py
tests/test_candidate_210_bundle.py::test_refuse_mixed_candidate_versions_at_startup
tests/test_release_manifest.py
tests/test_world_retention.py
tests/test_account_mail_worker.py
tests/test_account_routes.py::test_upkeep_removes_a_closed_account_with_its_records
tests/test_account_routes.py::test_a_failing_upkeep_job_is_reported_after_the_others_had_their_turn

独立 PostgreSQL
tests/test_heim_auto_postgres.py
tests/test_heim_migration_postgres.py
tests/test_heim_receipt_closed_postgres.py
tests/test_heim_routes_postgres.py
tests/test_heim_store_postgres.py
tests/test_world_migration_postgres.py
tests/test_world_store_postgres.py
tests/test_accounts_sync_postgres.py
tests/test_postgres_integration.py
tests/test_group_postgres.py::test_group_preserves_141_migrations_and_only_known_additions_follow
tests/test_group_postgres.py::test_old_new_old_namespaces_and_schema_unchanged

容量与样式
tests/test_circle_storage.py
tests/test_interface_styles.py

浏览器
tests/browser/test_circle_features.py
tests/browser/test_circles.py
tests/browser/test_preview_circles.py
tests/browser/test_world_admin.py
tests/browser/test_home_layout.py
tests/browser/test_pages.py::test_every_page_and_sheet_fits_and_names_its_controls
tests/browser/test_account_spaces.py::test_another_tab_releases_previous_owners_content_at_sign_out

Node
public_frontend_src/tests/circles.test.mjs
```

</details>

## 八、已确认的安排和上线前事项

已落实的六人全天排期、只限制提醒、默认模拟加自选真实天气、7 天和 30 天滚动保留、角色收藏永久、玩家帖不可收藏，以及纯文字双圈隔离不再列作开放问题。

1. 审阅三档名单与例句，确认寿星优先、两整日轮换和私人房间不算共同地点。多名点名超出文字名额时，当前先安排直接回应，再以赞补足，仍不突破硬上限。
2. 本地候选开放前台自动互动和自选城市天气，托管执行继续关闭。上线前核对非商业使用条件、城市覆盖与多进程额度。
3. 本地候选世界圈不设敏感词库，不做事前审核。发帖及评论直发，由授权站长在站内处理。上线前核对规则与隐私文案、站长身份和独立授权、申诉渠道、撤权和回滚能力。
4. 确认既有玩家的过期告知和迁移安排，核实真实磁盘与备份余量，决定分级停写、额外账本保留窗口和扩容预算。先核实旧帖保护标记并公告，收藏入口可用后另行启动统一七天倒计时。禁止在只迁到 0027 时先运行清理。图片仅留评估，未经另行确认不得开放。

### 上一轮给 Claude / Opus 的接续提示（历史记录）

> 请在当前 `claude/snow-2.1.0-ui` 工作树保留全部未提交内容。先读 `App/docs/2.1.0/circles-handoff.md` 和 `ui-handoff.md`，按第五节启动双圈本机合成演示。另用 `python -B -m scripts.preview_circles --reviewer` 检查审核员入口和私有台。以这份文件和负责人最新决定为准。接手首页左右布局、按钮尺度、圈子及管理页视觉、动效和跨端适配。保持首页仅一位角色，海姆与世界严格隔离，保留未勾选的授权、费用说明、举报和申诉、真实天气署名及到期提醒。双圈保持纯文字，保留四类聊天的识图能力校验。外观认知暂时搁置。首屏只剩 111 B，尽量拆分延迟加载，改完重建资源清单。按原计划跑全平台、WebView 91、旧客户端、截图、完整回归、可重建候选包与发布验收。不要把模拟演示或单项通过视为生产批准。既有发布冻结、密钥、备份和回滚依据都需保留。不得因本次交接改线上配置，未获相应验收批准不得上线。

## 九、改动文件逐项说明

本节保留此前接手后的第一批改动。12 月 29 日新增和继续修改的文件按路径列在[本轮逐项改动](changes-1229.md)，同一路径的最新说明以补充清单为准。

与 `App/runtime/ui-acceptance-2.1.0/tree.txt` 所记录的 `bffa02747e03c1acfe9274a335a85fb9f6b79189` 比较，归一化换行后共 94 个文件，新增 45 个，修改 49 个。仅列本轮增量，路径相对 App，忽略可重建的临时数据。

### 账号、配置与通用服务

|文件|类型|说明|
|---|---|---|
|[`backend/snow_app/accounts/runtime.py`](../../backend/snow_app/accounts/runtime.py)|修改|登记新表并在已有账号维护中分批清理两圈过期根帖。|
|[`backend/snow_app/config.py`](../../backend/snow_app/config.py)|修改|读取海姆自动、托管、真实天气和私有词表配置。|
|[`backend/snow_app/content_filter.py`](../../backend/snow_app/content_filter.py)|新增|本地加载和归一化私有词表并只返回分类。|
|[`backend/snow_app/feedback_worker.py`](../../backend/snow_app/feedback_worker.py)|修改|在反馈邮件进程中消费无正文的审核提醒。|

### 海姆圈服务

|文件|类型|说明|
|---|---|---|
|[`backend/snow_app/heim_circle/auto.py`](../../backend/snow_app/heim_circle/auto.py)|新增|接入共用的单次调用、结算、失败处理和自动接口。|
|[`backend/snow_app/heim_circle/auto_grants.py`](../../backend/snow_app/heim_circle/auto_grants.py)|新增|绑定授权、会话、线路、型号、时钟、确认凭据和进程心跳。|
|[`backend/snow_app/heim_circle/auto_queue.py`](../../backend/snow_app/heim_circle/auto_queue.py)|新增|处理排期、领取、追问合并、补做、额度预留和多端更新序号。|
|[`backend/snow_app/heim_circle/contracts.py`](../../backend/snow_app/heim_circle/contracts.py)|修改|校验收藏、近期评论、自动授权和时区请求。|
|[`backend/snow_app/heim_circle/plan.py`](../../backend/snow_app/heim_circle/plan.py)|新增|按账号与日期抽六位角色并安排互动、节气和季节话题。|
|[`backend/snow_app/heim_circle/plan_rules.py`](../../backend/snow_app/heim_circle/plan_rules.py)|新增|集中定义角色权重、概率、上限和时段参数。|
|[`backend/snow_app/heim_circle/receipts.py`](../../backend/snow_app/heim_circle/receipts.py)|修改|区分自动与单次邀请回执，保留只查费用的恢复路径。|
|[`backend/snow_app/heim_circle/retention.py`](../../backend/snow_app/heim_circle/retention.py)|新增|识别历史作者，按根帖期限清理并排除永久收藏。|
|[`backend/snow_app/heim_circle/routes.py`](../../backend/snow_app/heim_circle/routes.py)|修改|注册收藏和自动接口，在手动发言后安排互动。|
|[`backend/snow_app/heim_circle/sealing.py`](../../backend/snow_app/heim_circle/sealing.py)|修改|把授权和任务纳入独立加密及换钥。|
|[`backend/snow_app/heim_circle/store.py`](../../backend/snow_app/heim_circle/store.py)|修改|处理时间线、收藏、近期评论、合并点赞通知和发布容量。|
|[`backend/snow_app/heim_circle/topics.py`](../../backend/snow_app/heim_circle/topics.py)|新增|按日程、天气、节日和近期内容构建提示，拒绝越界或近似输出。|
|[`backend/snow_app/heim_circle/weather.py`](../../backend/snow_app/heim_circle/weather.py)|新增|生成模拟天气并支持缓存自选城市的真实天气。|
|[`backend/snow_app/heim_circle/worker.py`](../../backend/snow_app/heim_circle/worker.py)|新增|为托管线路提供专用进程、心跳和排他领取。|

### 公开接口集成

|文件|类型|说明|
|---|---|---|
|[`backend/snow_app/public_main.py`](../../backend/snow_app/public_main.py)|修改|接入账号维护与线路变化后的海姆授权失效。|
|[`backend/snow_app/public_service.py`](../../backend/snow_app/public_service.py)|修改|允许按计划日期取得日程，保留原有当天默认值。|

### 世界圈与审核

|文件|类型|说明|
|---|---|---|
|[`backend/snow_app/world_circle/access.py`](../../backend/snow_app/world_circle/access.py)|修改|统一世界圈可见性、双向屏蔽和到期检查。|
|[`backend/snow_app/world_circle/admin.py`](../../backend/snow_app/world_circle/admin.py)|修改|只在私有管理服务提供审核页面和裁定接口。|
|[`backend/snow_app/world_circle/console.css`](../../backend/snow_app/world_circle/console.css)|新增|补足审核列表、上下文和表单的基本布局。|
|[`backend/snow_app/world_circle/console.html`](../../backend/snow_app/world_circle/console.html)|新增|建立私有审核登录、队列筛选、分页和退出结构。|
|[`backend/snow_app/world_circle/console.js`](../../backend/snow_app/world_circle/console.js)|新增|处理管理会话、纯文本显示、超时清屏、处置和复核。|
|[`backend/snow_app/world_circle/contracts.py`](../../backend/snow_app/world_circle/contracts.py)|修改|增加标题、规则确认、举报分类和处置请求校验。|
|[`backend/snow_app/world_circle/mailer.py`](../../backend/snow_app/world_circle/mailer.py)|新增|处理匿名邮件入队、限时领取、退避和成功删除。|
|[`backend/snow_app/world_circle/moderation.py`](../../backend/snow_app/world_circle/moderation.py)|修改|合并举报并按角色权限展示案件，处理一次申诉。|
|[`backend/snow_app/world_circle/penalties.py`](../../backend/snow_app/world_circle/penalties.py)|新增|保存警告、禁言、解除和撤销记录。|
|[`backend/snow_app/world_circle/retention.py`](../../backend/snow_app/world_circle/retention.py)|新增|按根帖三十天期限限制可见性并分批移除关联内容。|
|[`backend/snow_app/world_circle/routes.py`](../../backend/snow_app/world_circle/routes.py)|修改|接入规则确认和发布前检查，分离公开与私有接口。|
|[`backend/snow_app/world_circle/rules.py`](../../backend/snow_app/world_circle/rules.py)|新增|集中保存规则全文和当前版本。|
|[`backend/snow_app/world_circle/sealing.py`](../../backend/snow_app/world_circle/sealing.py)|修改|将标题、举报分类和处罚证据接入加密与换钥。|
|[`backend/snow_app/world_circle/store.py`](../../backend/snow_app/world_circle/store.py)|修改|增加摘要、楼层、发言校验和旧请求重放保护。|

### 文档和测量

|文件|类型|说明|
|---|---|---|
|[`docs/2.1.0/circle-storage-results.json`](../../docs/2.1.0/circle-storage-results.json)|新增|记录五组本机 PostgreSQL 表、索引、归档和保留实测。|
|[`docs/2.1.0/circles-handoff.md`](../../docs/2.1.0/circles-handoff.md)|新增|汇总功能、验收、上线条件与下一步交接。|
|[`docs/2.1.0/heim-circle.md`](../../docs/2.1.0/heim-circle.md)|修改|更新私密时间线、收藏、授权、计费及接口说明。|
|[`docs/2.1.0/heim-content.md`](../../docs/2.1.0/heim-content.md)|新增|记录角色分档、例句、排期试算、天气条款和输入长度。|
|[`docs/2.1.0/privacy-changes.md`](../../docs/2.1.0/privacy-changes.md)|修改|只更新圈子、自动费用、天气、审核和保留的隐私草稿。|
|[`docs/2.1.0/storage-evaluation.md`](../../docs/2.1.0/storage-evaluation.md)|新增|估算磁盘与备份门槛，比较未来图片成本和删除方案。|
|[`docs/2.1.0/world-circle.md`](../../docs/2.1.0/world-circle.md)|修改|记录文字广场、过滤、管理、限流及留存协议。|

### 迁移与候选开关

|文件|类型|说明|
|---|---|---|
|[`migrations/versions/20261228_0025_heim_auto.py`](../../migrations/versions/20261228_0025_heim_auto.py)|新增|增加五张海姆自动互动表与索引。|
|[`migrations/versions/20261228_0026_world_forum.py`](../../migrations/versions/20261228_0026_world_forum.py)|新增|增加六张世界圈扩展表与提醒队列最小权限。|
|[`migrations/versions/20261228_0027_circle_retention.py`](../../migrations/versions/20261228_0027_circle_retention.py)|新增|增加独立收藏、历史作者分类和两圈过期索引。|
|[`ops/candidate-flags/2.1.0.env`](../../ops/candidate-flags/2.1.0.env)|修改|显式关闭三个新增开关，保留世界圈关闭。|
|[`ops/deploy.sh`](../../ops/deploy.sh)|修改|同步候选参数白名单及布尔值检查，未执行部署。|

### 玩家前端

|文件|类型|说明|
|---|---|---|
|[`public_frontend/app.js`](../../public_frontend/app.js)|修改|挂载独立圈子路由、首页延迟入口并兼容旧地址。|
|[`public_frontend/assets-manifest.json`](../../public_frontend/assets-manifest.json)|修改|按构建脚本重新生成前端资源清单。|
|[`public_frontend/modules/circles.mjs`](../../public_frontend/modules/circles.mjs)|修改|校验双圈响应、会话、近期已看标记与服务端过期时间。|
|[`public_frontend/modules/heim-auto.mjs`](../../public_frontend/modules/heim-auto.mjs)|新增|校验自动接口、线路、时区、免打扰和用量。|
|[`public_frontend/modules/runtime.js`](../../public_frontend/modules/runtime.js)|修改|由现有 TypeScript 源重新打包受限的错误提示传递。|
|[`public_frontend/ui/circle-home.js`](../../public_frontend/ui/circle-home.js)|新增|空闲后读取最多三条摘要，隐藏、切号及到期时清理。|
|[`public_frontend/ui/circle-page.js`](../../public_frontend/ui/circle-page.js)|新增|处理切圈、访客引导、返回和页面恢复。|
|[`public_frontend/ui/circle-weather.js`](../../public_frontend/ui/circle-weather.js)|新增|在「隐私与关于」写出天气资料的来源、许可和改写说明。|
|[`public_frontend/ui/circles.css`](../../public_frontend/ui/circles.css)|修改|仅提供列表、操作区及规则阅读的基本布局。|
|[`public_frontend/ui/circles.js`](../../public_frontend/ui/circles.js)|修改|实现时间线、近期三评、收藏、详情、通知和广场交互。|
|[`public_frontend/ui/heim-auto.js`](../../public_frontend/ui/heim-auto.js)|新增|管理前台时钟、费用确认、状态更新、关闭失败保护及回执。|
|[`public_frontend/ui/heim-invitations.js`](../../public_frontend/ui/heim-invitations.js)|修改|复用邀请用量记录并保留原单次确认流程。|
|[`public_frontend/ui/home.js`](../../public_frontend/ui/home.js)|修改|在首页增加唯一挂载点和就绪状态。|
|[`public_frontend/ui/pages.js`](../../public_frontend/ui/pages.js)|修改|移除设置分组、旧侧栏和原圈子挂载。|
|[`public_frontend/ui/usage.js`](../../public_frontend/ui/usage.js)|修改|在用量页接入账号自动回执。|
|[`public_frontend/ui/world-forum.js`](../../public_frontend/ui/world-forum.js)|新增|处理规则、明确同意、禁言、求助和处罚文案。|
|[`public_frontend_src/src/transport.ts`](../../public_frontend_src/src/transport.ts)|修改|仅向世界圈错误传递获准显示的类别与帮助提示。|
|[`public_frontend_src/tests/circles.test.mjs`](../../public_frontend_src/tests/circles.test.mjs)|修改|验证协议隔离、时钟、收藏边界、授权和用量格式。|

### 预览、构建与估算

|文件|类型|说明|
|---|---|---|
|[`scripts/circle_preview_controls.js`](../../scripts/circle_preview_controls.js)|新增|提供合成场景、拨钟和暂停控件。|
|[`scripts/measure_circle_storage.py`](../../scripts/measure_circle_storage.py)|新增|用独立 PostgreSQL 测量五组活动、清理与归档。|
|[`scripts/prepare_candidate_210.py`](../../scripts/prepare_candidate_210.py)|修改|更新候选迁移头和能力默认关闭的核对。|
|[`scripts/preview_circles.py`](../../scripts/preview_circles.py)|新增|在临时目录启动玩家与审核演示，替换模型和天气。|

### 浏览器专项

|文件|类型|说明|
|---|---|---|
|[`tests/browser/test_circle_features.py`](../../tests/browser/test_circle_features.py)|新增|验证授权、天气、摘要、关闭失败、收藏和异端刷新。|
|[`tests/browser/test_circles.py`](../../tests/browser/test_circles.py)|修改|调整入口断言并保留切号、屏蔽、重试及邀请测试。|
|[`tests/browser/test_preview_circles.py`](../../tests/browser/test_preview_circles.py)|新增|验证双端口隔离、全天六位作者和审核场景。|
|[`tests/browser/test_world_admin.py`](../../tests/browser/test_world_admin.py)|新增|验证私有管理身份、纯文本、禁言、申诉和到期清屏。|

### 接口与数据库专项

|文件|类型|说明|
|---|---|---|
|[`tests/test_accounts_sync_postgres.py`](../../tests/test_accounts_sync_postgres.py)|修改|核对新增关系、账号清除和受限数据库角色。|
|[`tests/test_candidate_210_bundle.py`](../../tests/test_candidate_210_bundle.py)|修改|同步候选包迁移头及运行时预期。|
|[`tests/test_candidate_210_contracts.py`](../../tests/test_candidate_210_contracts.py)|修改|核对配置快照关闭和非法参数拒绝。|
|[`tests/test_circle_storage.py`](../../tests/test_circle_storage.py)|新增|验证合成密文计量、归档、收藏与到期结果。|
|[`tests/test_group_postgres.py`](../../tests/test_group_postgres.py)|修改|限定旧群聊兼容检查允许的新增迁移。|
|[`tests/test_heim_auto.py`](../../tests/test_heim_auto.py)|新增|验证授权、计费、预留名额、重复领取、时钟、撤权与断线。|
|[`tests/test_heim_auto_postgres.py`](../../tests/test_heim_auto_postgres.py)|新增|在 PostgreSQL 验证托管与前台并发及旧新旧兼容。|
|[`tests/test_heim_plan.py`](../../tests/test_heim_plan.py)|新增|验证全年轮换、全天分布、四千日试算和互动概率。|
|[`tests/test_heim_routes.py`](../../tests/test_heim_routes.py)|修改|验证收藏、近期评论、到期边界及邀请契约。|
|[`tests/test_heim_store.py`](../../tests/test_heim_store.py)|修改|验证收藏分页、合并赞、级联、加密与重放。|
|[`tests/test_heim_store_postgres.py`](../../tests/test_heim_store_postgres.py)|修改|在 PostgreSQL 验证海姆存储、角色权限与清理。|
|[`tests/test_heim_topics.py`](../../tests/test_heim_topics.py)|新增|核对事实、语气、季节节日、相似输出及输入长度。|
|[`tests/test_heim_weather.py`](../../tests/test_heim_weather.py)|新增|用模拟响应验证缓存、并发、季节和故障处理。|
|[`tests/test_postgres_integration.py`](../../tests/test_postgres_integration.py)|修改|同步完整迁移链和旧表结构允许范围。|
|[`tests/test_release_manifest.py`](../../tests/test_release_manifest.py)|修改|核对发布参数模板及部署白名单。|
|[`tests/test_world_filter.py`](../../tests/test_world_filter.py)|新增|验证词表格式、变体、求助分类及合成误拦。|
|[`tests/test_world_mail.py`](../../tests/test_world_mail.py)|新增|验证提醒最小化、限时锁、失败退避和消费。|
|[`tests/test_world_migration_postgres.py`](../../tests/test_world_migration_postgres.py)|修改|核对旧应用读写、重放、过期和邮件角色权限。|
|[`tests/test_world_retention.py`](../../tests/test_world_retention.py)|新增|验证到期前后一毫秒、审核材料清理和申诉保留。|
|[`tests/test_world_routes.py`](../../tests/test_world_routes.py)|修改|验证同源接口、规则改版、身份、过滤及禁言。|
|[`tests/test_world_store.py`](../../tests/test_world_store.py)|修改|验证标题回退、楼层、举报、处罚、撤销和换钥。|
|[`tests/test_world_store_postgres.py`](../../tests/test_world_store_postgres.py)|修改|验证数据库上并发举报、申诉、受限角色和到期互斥。|
