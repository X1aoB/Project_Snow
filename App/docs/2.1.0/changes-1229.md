# 小吉终端 2.1.0 · 12 月 29 日改动明细

本页补充[圈子交接](circles-handoff.md)第九节。以本轮接续时的文件摘要为准，列出 101 个新增或继续修改的路径。基线是已有改动的隔离工作树，非独立发布包。既有修改以原交接记录为准。

## 构建、网关与发布

| 相对 App 的路径 | 本轮用途 |
| --- | --- |
| [`../.github/workflows/nightly-image-security.yml`](../../../.github/workflows/nightly-image-security.yml) | 把检索镜像的构建、指纹核对、离线推理和扫描串起来，保留失败条件及清理。 |
| [`ops/candidate-flags/2.1.0.env`](../../ops/candidate-flags/2.1.0.env) | 显式保持正式审核开关关闭。 |
| [`ops/deploy.sh`](../../ops/deploy.sh) | 同步候选审核开关白名单，私有词表及其摘要不进入候选开关。 |
| [`ops/letter_worker/launch.py`](../../ops/letter_worker/launch.py) | 收紧来信进程启动前的配置校验并避免输出私密配置。 |
| [`ops/world_review/compose.review.yml`](../../ops/world_review/compose.review.yml) | 提供可选的回环审核进程模板，只读挂载受限角色密码和账号密钥。 |
| [`scripts/browser_lanes.py`](../../scripts/browser_lanes.py) | 在浏览器销毁超时或运行线程异常时保留失败记录和后续执行结果。 |
| [`scripts/check_210_readiness.py`](../../scripts/check_210_readiness.py) | 新增仅使用显式输入与布尔条件的离线上线检查。 |
| [`scripts/ci_suites.py`](../../scripts/ci_suites.py) | 修正按文件分组时超时重排的问题并核对测试归属。 |
| [`scripts/measure_circle_storage.py`](../../scripts/measure_circle_storage.py) | 更新容量测量表范围与迁移版本，使用合成数据复核增量。 |
| [`scripts/prepare_candidate_210.py`](../../scripts/prepare_candidate_210.py) | 将审核开关纳入候选配置一致性检查。 |
| [`scripts/preview_circles.py`](../../scripts/preview_circles.py) | 新增独立审核员演示，使用临时账号和自然走时，禁用模拟时钟与切号。 |
| [`scripts/report_trivy_findings.py`](../../scripts/report_trivy_findings.py) | 让空报告、结构错误或身份不符的扫描结果以失败结束。 |

## 后端与迁移

| 相对 App 的路径 | 本轮用途 |
| --- | --- |
| [`backend/snow_app/accounts/routes.py`](../../backend/snow_app/accounts/routes.py) | 仅为具备资格的同一登录开放审核验证与锁定，公开账号页不返回案件。 |
| [`backend/snow_app/accounts/runtime.py`](../../backend/snow_app/accounts/runtime.py) | 让本机合成库按顺序加载旧帖保护和审核授权两项迁移。 |
| [`backend/snow_app/accounts/store.py`](../../backend/snow_app/accounts/store.py) | 管理员换任时撤销上一次任职的审核授权，防止换回后继续使用旧凭证。 |
| [`backend/snow_app/config.py`](../../backend/snow_app/config.py) | 增加独立审核开关和私有词表摘要设置，默认不启用。 |
| [`backend/snow_app/content_filter.py`](../../backend/snow_app/content_filter.py) | 校验私有词表格式、别名、文件稳定性和获批摘要，归一处理变体。 |
| [`backend/snow_app/heim_circle/contracts.py`](../../backend/snow_app/heim_circle/contracts.py) | 为旧动态列表增加独立的布尔查询字段和互斥检查。 |
| [`backend/snow_app/heim_circle/retention.py`](../../backend/snow_app/heim_circle/retention.py) | 标记升级前待收藏的角色帖并按统一过渡期与正常期限的较晚者清理。 |
| [`backend/snow_app/heim_circle/store.py`](../../backend/snow_app/heim_circle/store.py) | 区分过渡期、收藏和普通时间线，返回历史标记、到期时间与分页。 |
| [`backend/snow_app/heim_circle/topics.py`](../../backend/snow_app/heim_circle/topics.py) | 让需要过滤的海姆选题与自动互动使用对应的私有词表校验。 |
| [`backend/snow_app/heim_circle/worker.py`](../../backend/snow_app/heim_circle/worker.py) | 启动海姆托管进程时检查旧帖标记和统一起点表。 |
| [`backend/snow_app/public_main.py`](../../backend/snow_app/public_main.py) | 按开关发布审核能力，保留账号授权和私有审核服务的边界。 |
| [`backend/snow_app/world_circle/admin.py`](../../backend/snow_app/world_circle/admin.py) | 分离正式一次性认证与合成预览登录，加入兑换、核验和退出接口。 |
| [`backend/snow_app/world_circle/appoint.py`](../../backend/snow_app/world_circle/appoint.py) | 提供交互式资格查询、授予和撤销命令，管理员邮箱在终端隐藏输入。 |
| [`backend/snow_app/world_circle/console.html`](../../backend/snow_app/world_circle/console.html) | 为私有审核台添加凭证说明和状态定位点。 |
| [`backend/snow_app/world_circle/console.js`](../../backend/snow_app/world_circle/console.js) | 在内存中兑换和使用凭证，双时钟检查有效期，逾时无法验证时清空案件。 |
| [`backend/snow_app/world_circle/moderation.py`](../../backend/snow_app/world_circle/moderation.py) | 在受保护的处置历史中记录审核人代号。 |
| [`backend/snow_app/world_circle/private.py`](../../backend/snow_app/world_circle/private.py) | 启动只提供私有审核功能的服务并检查数据库角色和授权边界。 |
| [`backend/snow_app/world_circle/reviewer.py`](../../backend/snow_app/world_circle/reviewer.py) | 绑定现任席位、授权和原始登录，处理一次领取、兑换、限时操作与撤销。 |
| [`backend/snow_app/world_circle/routes.py`](../../backend/snow_app/world_circle/routes.py) | 向世界圈事务传递正式词表摘要和独立审核要求。 |
| [`backend/snow_app/world_circle/store.py`](../../backend/snow_app/world_circle/store.py) | 发言前核验词表和有效审核授权，缺条件时统一暂停新发言。 |
| [`migrations/versions/20261229_0028_heim_grace.py`](../../migrations/versions/20261229_0028_heim_grace.py) | 新增历史帖标记和全站唯一的收藏保护起点，迁移不开始计时。 |
| [`migrations/versions/20261229_0029_world_review.py`](../../migrations/versions/20261229_0029_world_review.py) | 增加独立审核授权与凭证摘要表，限制常驻 API 的写入权限。 |

## 网页与公共模块

| 相对 App 的路径 | 本轮用途 |
| --- | --- |
| [`public_frontend/assets-manifest.json`](../../public_frontend/assets-manifest.json) | 重新生成公开资源摘要，覆盖审核入口、旧动态和来信修正。 |
| [`public_frontend/modules/circles.mjs`](../../public_frontend/modules/circles.mjs) | 传递旧动态查询条件并处理分页与过渡期字段。 |
| [`public_frontend/modules/phone-letters.mjs`](../../public_frontend/modules/phone-letters.mjs) | 合并同一授权期间重复的原生唤醒，避免同时覆盖来信安排。 |
| [`public_frontend/modules/snow-pager.js`](../../public_frontend/modules/snow-pager.js) | 编辑时按翻页键保留输入焦点，避免键盘收起触发重新分页，保留原生键盘导航和翻页点击。 |
| [`public_frontend/ui/account.js`](../../public_frontend/ui/account.js) | 在桌面账号页只向已获授权的管理员展示审核入口。 |
| [`public_frontend/ui/circles.js`](../../public_frontend/ui/circles.js) | 新增旧动态页签、期限与删除提示，网络请求期间同步锁定列表和详情操作。 |
| [`public_frontend/ui/home.js`](../../public_frontend/ui/home.js) | 延迟装入圈子摘要时保留原首页控件、教程锚点和正在操作的键盘焦点。 |
| [`public_frontend/ui/login.js`](../../public_frontend/ui/login.js) | 在重新验证时核对登录归属。换号或失权时立即清空密码与验证码，丢弃迟到的审核响应。 |
| [`public_frontend/ui/news.js`](../../public_frontend/ui/news.js) | 在用户明确开启来信的写入期间协调前台恢复与同步事件。 |
| [`public_frontend/ui/pages.js`](../../public_frontend/ui/pages.js) | 在手机「我的」按已验证的在任审核资格显示入口。 |
| [`public_frontend/ui/review.js`](../../public_frontend/ui/review.js) | 仅显示一次性凭证，支持到期清空和主动锁定，接到失权通知时立即移除凭证输入框。 |
| [`public_frontend_src/tests/circles.test.mjs`](../../public_frontend_src/tests/circles.test.mjs) | 验证只取旧动态的请求和客户端参数约束。 |

## 浏览器回归

| 相对 App 的路径 | 本轮用途 |
| --- | --- |
| [`tests/browser/lanes.json`](../../tests/browser/lanes.json) | 把新增的审核、旧动态及兼容性回归纳入浏览器分组。 |
| [`tests/browser/test_account_spaces.py`](../../tests/browser/test_account_spaces.py) | 把旧备份的写入占用拒绝和成功合并分开验证，重复导入要等每次独立回执，再复查费用、凭证和记录。 |
| [`tests/browser/test_avatar_colors.py`](../../tests/browser/test_avatar_colors.py) | 按内核实测头像像素和加载状态，保留强制暗色专测并核实截图引起的样式事件。 |
| [`tests/browser/test_circle_features.py`](../../tests/browser/test_circle_features.py) | 覆盖旧动态收藏、取消后的立即删除提示、加载锁定及恢复操作。 |
| [`tests/browser/test_midnight_manual_delivery.py`](../../tests/browser/test_midnight_manual_delivery.py) | 让旧版驱动也能控制合成跨日时钟，核查四个聊天场景的手动发言。 |
| [`tests/browser/test_phone_invitation.py`](../../tests/browser/test_phone_invitation.py) | 核实邀请唤醒切号时首页摘要请求被原 Cookie 拒绝，不展示上一账号内容。 |
| [`tests/browser/test_phone_letter_access.py`](../../tests/browser/test_phone_letter_access.py) | 核对撤权实际完成后再检查后台计划，兼容不同驱动能力。 |
| [`tests/browser/test_phone_letter_continuity.py`](../../tests/browser/test_phone_letter_continuity.py) | 在同意来信期间插入同步与恢复事件，要求最终只有一份许可和计划。 |
| [`tests/browser/test_phone_letter_handoff.py`](../../tests/browser/test_phone_letter_handoff.py) | 切换模拟会话后核对首页摘要因会话不匹配被拒，过期通知不能接管页面。 |
| [`tests/browser/test_phone_letter_worker.py`](../../tests/browser/test_phone_letter_worker.py) | 固定同一合成设备的日程偏移，避免冷启动在跨日边界回到授权之前。 |
| [`tests/browser/test_phone_lifecycle.py`](../../tests/browser/test_phone_lifecycle.py) | 确保模拟文档离站后再清除路由，只暂停首轮图标加载。 |
| [`tests/browser/test_phone_viewport.py`](../../tests/browser/test_phone_viewport.py) | 检查小聚里编辑动作时点翻页按钮可移动一页，同时保留动作焦点及两种草稿。 |
| [`tests/browser/test_preview_circles.py`](../../tests/browser/test_preview_circles.py) | 在两个临时回环端口完成审核员重验、私有查阅与远程锁定。 |
| [`tests/browser/test_review_access.py`](../../tests/browser/test_review_access.py) | 验证手机和电脑的身份门槛、到期、失联、换号和私有案件隔离，在撤权回调内核对未提交密码和已签发凭证。 |
| [`tests/browser/test_stage_handoff.py`](../../tests/browser/test_stage_handoff.py) | 在场景内容刷新后以正在显示的角色图为基准复查切换。 |
| [`tests/browser/test_stage_page_controls.py`](../../tests/browser/test_stage_page_controls.py) | 在前后翻页之间停留超过输入框失焦宽限期，检查焦点、页数、可点区域和草稿。 |
| [`tests/browser/test_surface_welcome.py`](../../tests/browser/test_surface_welcome.py) | 延迟圈子模块到更新公告之后，验证焦点、无障碍说明、排序与控件身份不变。 |
| [`tests/browser/test_voice_channels.py`](../../tests/browser/test_voice_channels.py) | 把小游戏语音断言绑定到本轮已完成的用户消息和回复。 |
| [`tests/browser/test_voice_rounds.py`](../../tests/browser/test_voice_rounds.py) | 以第二次用户确认后的实际回复确认进度，核对待查结果的角色没有重复抽取。 |
| [`tests/browser/test_world_admin.py`](../../tests/browser/test_world_admin.py) | 按私有台的实际请求与当前浏览器能力验证登录、案件和退出。 |

## 接口、资料与数据库回归

| 相对 App 的路径 | 本轮用途 |
| --- | --- |
| [`tests/test_accounts_sync_postgres.py`](../../tests/test_accounts_sync_postgres.py) | 同步账号、审核和历史动态相关的数据库迁移验证。 |
| [`tests/test_candidate_210_bundle.py`](../../tests/test_candidate_210_bundle.py) | 在可销毁测试仓库中按当前目标开关和探测器校验候选包。 |
| [`tests/test_candidate_210_contracts.py`](../../tests/test_candidate_210_contracts.py) | 断言候选审核开关的默认值和受限发布参数。 |
| [`tests/test_check_210_readiness.py`](../../tests/test_check_210_readiness.py) | 覆盖离线缺项、配置伪造、摘要不符、路径约束和敏感字段防泄露。 |
| [`tests/test_ci_browser_lanes.py`](../../tests/test_ci_browser_lanes.py) | 模拟退出超时与执行异常，要求生成可追溯失败且后续测试继续。 |
| [`tests/test_ci_liveness.py`](../../tests/test_ci_liveness.py) | 验证夜检中的推理探测、超时和清理分支。 |
| [`tests/test_ci_suites.py`](../../tests/test_ci_suites.py) | 覆盖按文件调度和超时后的任务归属，避免同一用例重复派发。 |
| [`tests/test_circle_storage.py`](../../tests/test_circle_storage.py) | 将合成容量测量的数据库版本断言更新到 0029。 |
| [`tests/test_deployment_contracts.py`](../../tests/test_deployment_contracts.py) | 核对检索镜像构建与夜间安全检查的实际命令。 |
| [`tests/test_group_postgres.py`](../../tests/test_group_postgres.py) | 同步群聊数据库兼容测试所需的新增表和迁移头。 |
| [`tests/test_heim_auto_postgres.py`](../../tests/test_heim_auto_postgres.py) | 检查新旧角色帖自动处理与数据库权限边界。 |
| [`tests/test_heim_migration_postgres.py`](../../tests/test_heim_migration_postgres.py) | 用旧数据升级、切换和再次运行旧程序，验证保护期和权限。 |
| [`tests/test_heim_routes.py`](../../tests/test_heim_routes.py) | 覆盖旧动态筛选参数、互斥条件及过渡期字段。 |
| [`tests/test_heim_store.py`](../../tests/test_heim_store.py) | 核查不同作者和收藏状态下的过期、取消与回执规则。 |
| [`tests/test_heim_store_postgres.py`](../../tests/test_heim_store_postgres.py) | 在 PostgreSQL 中核查并发收藏、批量清理和历史帖保护。 |
| [`tests/test_heim_topics.py`](../../tests/test_heim_topics.py) | 补测自动选题使用本地过滤时遇到的无效配置。 |
| [`tests/test_postgres_integration.py`](../../tests/test_postgres_integration.py) | 核对迁移头、兼容旧版和失败时不改库的行为。 |
| [`tests/test_release_manifest.py`](../../tests/test_release_manifest.py) | 同步候选配置摘要与开关准入校验。 |
| [`tests/test_trivy_reporting.py`](../../tests/test_trivy_reporting.py) | 回放历史镜像告警，确保残缺扫描结果不能冒充通过。 |
| [`tests/test_world_filter.py`](../../tests/test_world_filter.py) | 复验格式、变体与摘要不符时的拒绝，并保护旧回执与申诉。 |
| [`tests/test_world_review_access.py`](../../tests/test_world_review_access.py) | 验证资格、重新验证、跨号、锁定和正式发言条件，撤权后再授同一账号也不能兑换先前凭证。 |
| [`tests/test_world_review_postgres.py`](../../tests/test_world_review_postgres.py) | 在真实 PostgreSQL 临时库核对并发兑换、换任、数据库角色和处置。 |
| [`tests/test_world_review_private.py`](../../tests/test_world_review_private.py) | 拒绝权限过高的审核进程配置，核验只读挂载与私有入口。 |

## 说明和验收

| 相对 App 的路径 | 本轮用途 |
| --- | --- |
| [`docs/2.1.0/activation-readiness.md`](activation-readiness.md) | 说明独立进程、文件授权、离线检查和人工核验步骤。 |
| [`docs/2.1.0/candidate.md`](candidate.md) | 更新候选开关、数据库迁移与兼容回退顺序。 |
| [`docs/2.1.0/changes-1229.md`](changes-1229.md) | 按实际路径记录本轮改动及每个文件涉及的行为。 |
| [`docs/2.1.0/ci-regression.md`](ci-regression.md) | 补充夜检分组、超时与镜像验证边界。 |
| [`docs/2.1.0/circles-handoff.md`](circles-handoff.md) | 汇总本轮接口、演示、验收和交给界面负责人的限制。 |
| [`docs/2.1.0/heim-circle.md`](heim-circle.md) | 说明历史角色帖筛选、收藏、过渡期时间和通知规则。 |
| [`docs/2.1.0/legacy-heim.md`](legacy-heim.md) | 提供旧帖公告草案、一次性起算流程和只读核验方法。 |
| [`docs/2.1.0/nightly-followup.md`](nightly-followup.md) | 区分旧主线失败、已复现的问题和仍需托管复核的项目。 |
| [`docs/2.1.0/privacy-changes.md`](privacy-changes.md) | 仅在草稿补充历史帖过渡、私有审核访问和临时凭证的说明。 |
| [`docs/2.1.0/review-access.md`](review-access.md) | 说明正式任命、账号重验、独立审核服务、锁定与交接。 |
| [`docs/2.1.0/storage-evaluation.md`](storage-evaluation.md) | 新增迁移 0029 下五种使用情景的首月及 90 天空间数据。 |
| [`docs/2.1.0/world-circle.md`](world-circle.md) | 更新正式发言条件和私有审核流程，移除旧令牌用于正式审核的说明。 |
