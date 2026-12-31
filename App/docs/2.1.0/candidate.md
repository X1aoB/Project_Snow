# 小吉终端 2.1.0 隔离候选

本流程在本地准备一个指定提交的网页和 API 配置，供零付费验收。前端、API 和隐私政策版本均为 2.1.0，隐私政策生效日为 2026-12-30。新数据流和文案需另行人审。构建或自检成功均不授权公开访问、部署、真实推送或收费。

## 从同一个提交构建和复验

在独立工作树的 `App` 下使用 Python 3.12 和已按 `requirements-public.txt` 安装的依赖。使用已提交的修改。输出目录须尚不存在，重新构建时换新目录，以保留原候选。脚本从当前 Git HEAD 导出前端和 API，使用临时 SQLite、随机测试密钥与进程内请求，无需账号、真实数据、外部服务或容器。

```sh
git rev-parse HEAD
python scripts/prepare_candidate_210.py --output runtime/candidate-210
python scripts/prepare_candidate_210.py --output runtime/candidate-210 --verify
python ops/letter_worker/launch.py --validate
```

`--verify` 从当前 HEAD 重新构建，核验文件清单、静态资源摘要、前端身份、配置与自检结果。换提交后应先切回原提交复验原件。独立选择器 [2.1.0-ui.json](../../ops/candidate-flags/2.1.0-ui.json) 只允许在 2.1.0 [正式选择器](../../config/public_frontend_release.json) 的字段之外增加 `preview_only: true`。正式签名重建时会拒绝这份候选前端。

| 导出文件 | 用途 |
| --- | --- |
| `candidate.json` | 记录源提交、网页身份、入口、资源数、数据库迁移头、隐私版本及环境和依赖锁摘要。仅作离线证据。 |
| `public-ui/` | 经过指纹处理的网页、前端身份与完整性清单。隔离 API 实例需要同一提交的后端及这里的三个静态目录和两份前端元数据。 |
| `ui-assets.json` | 交给现有 `mobile.personal.pack.ui_files`。桌面和手机只打包已校验的哈希 URL 文件，使用 `candidate.json` 里的入口，保留既有回退包。 |
| `api.env` | 隔离实例的版本及功能开关，按键值加载。运行所需的临时数据库、测试密钥、对象目录和已核准资源路径由隔离环境单独提供。不要把此文件打入客户端、写入共享环境或用作线上 SHA 覆盖文件。 |

自检核对 `/public/v1/build-info`、`/public/v1/config`、首页静态字节、桌面与移动端共用的包入口、未启用的来信样例和迁移头。打开“隐私与关于”时应显示 2.1.0。核对 API、前端身份与源提交一致，历史公告仍保留。自检不覆盖真实媒体、外部线路、网关、原生签名或推送。客户端验收另见 [Mac](mac-desktop.md) 和 [iOS](ios-acceptance.md)。

识图在模块加载时依赖 Pillow，即使关闭图片也需安装。自检验证当前版本与锁文件一致，并检查 JPEG、PNG 所需的 zlib 和 WebP。使用现有 `refreshed-runtime` 构建路径。锁文件变化时不得跳过 `pinned-runtime` 的旧锁一致性检查。

## 开关与停止顺序

候选开关模板为 [2.1.0.env](../../ops/candidate-flags/2.1.0.env)。仅接受小写 `true`、`false`。现有候选快照生成器将这些键冻结到各自环境，缺少新键时一律关闭。切换隔离实例前保存上一份配置和构建身份。变更后重启对应实例并复查配置接口。原始输出保持只读。

| API 开关 | 候选值 | 关闭后的行为 |
| --- | --- | --- |
| `PUBLIC_BACKGROUND_LETTERS_ENABLED` | true | 关闭新许可，仍可撤销、收件和清除。还要单独停掉已运行的 worker。 |
| `PUBLIC_HEIM_CIRCLE_V1` | true | 账号服务开启时，只允许本人的 [费用回执查回](heim-circle.md)，不读正文或未读数。 |
| `PUBLIC_HEIM_AUTO_V1` | true | 关闭新增自动授权和自动执行，保留撤销、核对与历史回执。 |
| `PUBLIC_HEIM_AUTO_WORKER_V1` | true | 关闭海姆托管，还要单独停进程和自动重启，核对已派发的任务。 |
| `PUBLIC_WEATHER_V1` | true | 关闭自选城市实时天气。未选城市仍可使用模拟场景。打开后也要等 `PUBLIC_HEIM_AUTO_V1` 打开才起作用。 |
| `PUBLIC_WORLD_CIRCLE_V1` | true | 不注册 [世界圈](world-circle.md) 接口，独立于海姆圈。 |
| `PUBLIC_WORLD_DIRECT_V1` | true | 关闭站内直发和站长入口。只有原有词表与私有审核体系完整就绪时旧模式才允许正式发言。 |
| `PUBLIC_WORLD_REVIEW_V1` | false | 关闭旧版私有审核台的配对授权。直发模式仍需核对在任站长及独立授权，详见[双圈直发与站长管理](circles-direct-1229.md)。 |
| `PUBLIC_IMAGE_INPUT_V1` | true | 在读取图片前以 403 `image_input_disabled` 拒绝新上传，同时关闭新验证。 |
| `PUBLIC_IMAGE_CHECK_V1` | true | 以 403 `image_check_disabled` 拒绝新付费验证。已确认支持的线路仍可在上传开启时使用。 |

图文聊天从原 JSON 聊天路径查回。图片验证从 `/public/v2/chat/image/check` 查回。两者都使用原主体、原 UUID 和 `X-Snow-Recovery-Only: 1`，不重传图片。详见[识图与计费](chat-images.md)。不确定的结果只凭原回执或账单核对。

后台来信和海姆圈后台托管的个人开关均默认关闭。两项服务各自要求有效登录、账号托管线路、对应独立进程的有效心跳和本人单独确认费用。后台来信还依赖场景和主动消息。开启服务或收到心跳不会代替个人授权。启用进程前先核对既有授权、待处理任务和费用结果未明的请求。

应用启动不会拉起后台进程。[来信样例](../../ops/letter_worker/candidate.toml) 关闭调度和 APNs。[双进程模板](../../ops/hosted_210/compose.hosted.yml) 保留 `--check`，预检通过即退出，不会写入心跳。在同一隔离库完成 0030 后，按[来信进程说明](../../ops/letter_worker/README.md)和[双进程预演](hosted-rehearsal.md)分别核对配置。海姆托管与 API 的天气开关须一致，天气预检需计入这两个进程。空库演练不得装入真实线路、许可或设备。

停用时先停止新许可，关闭对应进程的自动重启，再终止进程并等待在途请求收尾。确认在线标记失效、核对未知结果后才回退应用。即使版本号相同，切换候选提交或开关也须重新验收，不能复用原验收回执。

## 数据库和回退

在可销毁的本机 PostgreSQL 测试集群用独立账号执行下列回归。只把 `TEST_POSTGRES_URL` 指向这个合成集群。独立 worker 用例临时建库和配置测试角色。切勿指向共享主机或真实用户库。

```sh
python -m pytest -q tests/test_candidate_210_contracts.py tests/test_candidate_210_bundle.py tests/test_candidate_image_switches.py tests/test_letter_worker_candidate.py tests/test_heim_receipt_closed.py
python -m pytest -q tests/test_candidate_worker_postgres.py tests/test_background_letters_postgres.py tests/test_heim_migration_postgres.py tests/test_heim_receipt_closed_postgres.py tests/test_world_migration_postgres.py tests/test_image_access_postgres.py
```

从 2.0 的 0020 依序扩展到 0021 来信、0022 海姆圈、0023 世界圈、0024 推送登记许可、0025 海姆自动互动、0026 世界圈论坛、0027 滚动保留、0028 旧动态保护、0029 独立管理授权和 0030 世界圈只读记录。迁移使用库所有者，API 和 worker 仅使用 `project_snow_api`。回退前先关闭旧进程无法执行新档位和只读限制的功能。回退时同时恢复原已验收的应用、网页和该版本环境快照，保留新增表、授权变更及费用凭据。旧版运行期间的退出、删除和撤权需在重新开放前核对。不得降低数据库版本或重放可能收费的任务。

正式候选另需资源余量、可重建回退锚点、已批材料、隐私人审、网关核查、完整 CI、已提交公告的双 SHA 预检和准确候选验收回执。现有生产冻结与人工发布门禁继续生效。

运行 [离线启用检查](activation-readiness.md) 时，普通候选缺少私有条件会返回非零。审核台为独立可选服务，不能把 `ops/world_review/compose.review.yml` 并入常规发布。当前本地验证没有生成可签名的正式版本。

升级时避免停留在只有 0027 的应用上先执行维护。遵循[旧帖过渡安排](legacy-heim.md)，公告、收藏入口验收和统一启动是三个独立步骤。旧版回退时停止海姆自动与世界圈写入，锁定站长会话，若启用了旧版私有审核台则停止该进程，保留到期记录和处置回执。
