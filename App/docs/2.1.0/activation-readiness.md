# 小吉终端 2.1.0 启用前离线检查

**本地候选已启用双圈。** 2026-12-29 核对[候选开关](../../ops/candidate-flags/2.1.0.env)与[来信进程示例](../../ops/letter_worker/candidate.toml)。账号、海姆圈、前台自动互动、自选城市天气、世界圈直发、场景和主动消息已开。私有审核台、海姆托管、后台来信和 APNs 示例仍关。站长通过独立授权和重新验证后在站内管理。详见[双圈直发与站长管理](circles-direct-1229.md)。这些开关只描述候选文件。

[预检脚本](../../scripts/check_210_readiness.py)仅供本机准备，与构建、部署、授权和发布流程分开。在 `App` 下运行，建议使用候选 Python 3.12 环境。

```sh
python -I -B scripts/check_210_readiness.py
python -I -B scripts/check_210_readiness.py --only world --only heim_auto --only weather
python -I -B scripts/check_210_readiness.py --only heim_auto --only heim_worker --only weather
python -I -B scripts/check_210_readiness.py --only letters
```

脚本默认只读取仓库内的候选开关、来信示例和数据版本指针。不会装载服务环境、`.env`、密钥文件或个人运行目录，不连接数据库、天气、模型和邮箱，不发送心跳或派发任务。它只输出固定字段和布尔值。默认返回 **1**，表示仍缺材料。

| 退出码 | 含义 |
| --- | --- |
| 0 | 所选功能的离线材料齐备。仍须完成 `manual_review_required` 与各项 `manual_checks`，不构成任何授权 |
| 1 | `features.*.missing` 列出了关闭的开关、未声明的配置项、文件问题或预算风险。未声明仅指当前材料未提供，无法据此判断线上实际状态 |
| 2 | 选项、配置、文件格式或存放位置不符合约定。错误信息隐藏路径和内容 |

## 验证一份准备方案

可用 `--inventory` 传入仓库外的 UTF-8 JSON 清单，`--letter-config` 指定独立 TOML 副本。所有输入均限本地普通文件。请用绝对路径，不用网络盘、链接或带 `..` 的路径。不要在参数中传密钥、邮箱、真实账号、主机或线路标识。以下路径为示意。

```sh
python -I -B scripts/check_210_readiness.py --inventory /private/inventory.json --only world --only heim_auto --only weather
```

下例模拟单个进程的双圈配置名，没有真实凭据。脚本读取候选值，分别列出 `candidate_switches` 与 `proposed_changes`，不改动任何开关。

```json
{
  "weather_processes": 1,
  "api": [
    "PUBLIC_DATABASE_PASSWORD_FILE",
    "PUBLIC_ACCOUNT_KEYS_FILE",
    "PUBLIC_CREDENTIAL_KEY_FILE",
    "PUBLIC_STATE_HMAC_KEY_FILE",
    "PUBLIC_ENABLED_PROVIDERS",
    "HTTPS_PROXY"
  ]
}
```

- `switches` 只接受报告所列开关的布尔值。其余沿用候选原值。
- `api`、`admin`、`mail`、`heim_worker` 是各自进程已配置的**变量名数组**。只列准备有效的项目和为真的开关，禁止填变量值。按初次报告中的服务前缀分组填写。清单不验证变量内容、挂载、数据库连通性、密钥有效性或真实进程状态。
- `database_secret_file` 代表数据库连接材料。API 和海姆进程可声明 `PUBLIC_DATABASE_PASSWORD_FILE` 或 `PUBLIC_DATABASE_URL_FILE`，需另核对角色权限。独立审核服务和邮件进程分别只接受各自限定角色的 `PUBLIC_DATABASE_PASSWORD_FILE`。严禁把现有反馈管理端的库所有者连接提供给审核进程。可选 `smtp_port` 为 1 至 65535 的整数，默认 465。
- 仅旧版过滤模式用 `--world-filter` 指定私有文件和摘要。`filter_sha256` 是经授权后由运营方独立核对的运行文件字节摘要，64 位十六进制。使用同一词表的海姆进程还须声明 `heim_filter_sha256`，两者必须一致。脚本既不打印摘要，也不会根据传入文件自动填写它。
- `weather_processes` 填所有会查询真实天气的 API 和海姆进程总数。包含托管执行时至少计入各一份。脚本按[本版缓存和用量假设](heim-content.md)计算连续失败情形，每进程 48 城市 × 每小时 2 次 × 24 小时。每天达到 10,000 次或按 31 天达到 300,000 次时提示 `weather.failure_budget_risk`。这只是容量估计，重启、突发、共用出口流量和实际服务限额需另计。

## 世界圈直发

当前组合为账号、世界圈及直发开启，私有审核关闭。直发只需要 API 侧数据库和账号密钥。不要给这个组合配置过滤文件或摘要。举报和申诉留在站内，不依赖 `world_mail`。离线检查无法确认正式站长身份，须另行核验在任状态、独立授权、验证时限和撤权。详见[双圈直发与站长管理](circles-direct-1229.md)。

## 旧版私有审核兼容演练

仅供明确关闭直发后的历史配置回放，以下四项不用于当前候选。

[独立审核服务示例](../../ops/world_review/compose.review.yml) 只在验收后选用，常规 Compose、反馈管理端和公共网关都不承载审核入口。仅由在任管理员经独立授权使用，见[授权、换任和撤销步骤](review-access.md)。静态检查通过也不能证明有人值守，须另查授权状态、权限自检、登录与撤销、到信及端口隔离。

1. **词表与授权。** 格式沿用[世界圈 v1 JSON](world-circle.md#私有词表)。只在私有配置保存来源、许可范围、版本、审阅结论、误拦与漏拦复测记录。测试假词、候审草案和自行计算的摘要都不能替代正式授权。请勿把正文、私有路径或摘要放入 Git、候选开关文件、静态资源、日志或公开接口。
2. **绑定文件。** 授权后给 API 配置 `PUBLIC_WORLD_FILTER_PATH` 的独立只读挂载与 `PUBLIC_WORLD_FILTER_SHA256`。摘要按文件原字节计算，换行、BOM 或编码变化都需重新核对。限 2 MiB，UTF-8，可带 BOM。四类必填，别名须为单字到单字，不可链式替换，不同类别不能折叠为同一个词。演示保留开发模式的旧格式，正式配置缺摘要、错版、已知样例、无效或读中变化的文件一律停止新发言。每次检查重新读取，旧缓存不兜底。发言返回 `world_filter_unavailable`，阅读、删除和申诉仍可用。
3. **审核台。** API 与独立管理端都要有账号密钥、数据库和 `PUBLIC_ACCOUNTS_V1`、`PUBLIC_WORLD_CIRCLE_V1`、`PUBLIC_WORLD_REVIEW_V1`。确认同一候选库和账号密钥环。管理台只走受控回环入口，公共网关不得提供审核接口。由有权限的负责人核对现任管理员及单独授予的审核资格。账号重新验证后，在两分钟内一次性交换，审核会话至多到重新验证后十分钟，受原登录期限限制。验证退出、撤权、原会话失效、复核撤销与处置审计。反馈令牌不能替代正式审核授权。详见[授权实现](../../backend/snow_app/world_circle/reviewer.py)。
4. **邮件。** [反馈邮件进程](../../backend/snow_app/feedback_worker.py)需要独立队列角色、发件人、指定收件人、SMTP 主机、端口、用户名和密码文件。核对 TLS、队列权限与收件责任人。用假 SMTP 检查新举报或申诉只入队一次、发送失败退避、成功移除，邮件不带原文、身份、案件号或审核凭据。关闭世界圈入口不会清空已有邮件队列，`world_mail` 可独立检查。

## 自动互动、天气与来信

| 功能 | 离线依赖与隔离演练 |
| --- | --- |
| 海姆前台 | 账号、海姆、`PUBLIC_HEIM_AUTO_V1`、数据库、账号密钥、凭据密钥、状态签名和启用线路。用合成账号确认独立的 `heim-auto-v1` 费用同意、换线或换型号失效、次数上限、用量与撤销。世界圈直发时无需词表。若回放旧版过滤模式，准备生成前和结果返回后都会复验，失效不发布，不重发已出站请求 |
| 海姆托管 | 前台依赖外，API 和独立 [Heim 进程](../../backend/snow_app/heim_circle/worker.py)都须启用 `PUBLIC_HEIM_AUTO_WORKER_V1`。检查同库、账号密钥环、数据根目录与版本、状态密钥及编号、非订阅线路集合、出口代理、天气开关与已配置的词表一致。仅测试已独立同意托管、线路有效且主动选后台的合成账号。前台与后台争抢同任务只可计费一次 |
| 真实天气 | 前台自动互动、`PUBLIC_WEATHER_V1`、受控出口和进程数。重新审阅服务使用条件、非商业适用性、署名与总预算。测试只用固定响应，未选城使用基地模拟，主动选城后只发送公共中心坐标。核对三小时缓存、失败冷却半小时、超过六小时弃用和缺数据不冒充实况。历史内容也需保留来源说明 |
| 后台来信 | 账号、`PUBLIC_SCENE_ACTIONS_V2`、`PUBLIC_PROACTIVE_MESSAGES_ENABLED`、`PUBLIC_BACKGROUND_LETTERS_ENABLED` 和单独启用的[来信 TOML](../../ops/letter_worker/README.md)。脚本复用启动器的纯校验，核对数据版本与非空非订阅线路，绝不打开其引用文件。另核对同库、相同密钥、状态编号、数据版本与可托管线路集合。使用独立 `background-letter-cost-1`，不复用海姆、前台或通知授权。APNs 可独立关闭 |

### 演练与停止

- 先在合成环境执行下列定向回归。账号、线路、正文、邮件、天气、通知和模型结果均用合成材料。真实 PostgreSQL 的迁移及旧版→新版→旧版验证另在可销毁的隔离库完成。当前链应覆盖 `20261229_0028` 的旧帖保护、`20261229_0029` 的独立管理资格与 `20261230_0030` 的紧急只读记录。迁移本身不会开始旧帖倒计时、授予管理资格或开启只读。
- 在隔离环境验证普通玩家无法切换只读，站长启停后刷新核对，停用期间仍能举报和申诉。回退到不识别新策略的服务前，先停止自动互动及其后台进程，关闭世界圈与直发入口，保留授权、用量、申诉和只读记录。不要让旧进程按更高的上限继续执行。
- 账号与托管流程需在隔离环境观察两个独立心跳。各自每 15 秒发布，45 秒未更新就不应接受新的后台许可。来信启动器 `--validate` 仅检查语法。已启用进程的 `--check` 会访问数据库，不能当成本脚本的离线步骤。`--once` 会处理任务，可能计费或发送推送，禁止用作探活。
- 演练停止时关闭新许可，停止对应进程及自动重启，等在途任务收尾和心跳失效。核对不确定回执，不重试可能已收费的请求。回退保留扩展表、密钥环、账本、审核与过期记录，不在旧版恢复世界圈写入。正式启用仍需候选验收、容量与备份恢复验证及负责人决定。

```sh
python -B -m pytest -p no:cacheprovider -q tests/test_check_210_readiness.py tests/test_world_filter.py tests/test_world_routes.py tests/test_world_store.py tests/test_world_mail.py tests/test_account_mail_worker.py tests/test_heim_topics.py tests/test_heim_auto.py tests/test_heim_weather.py tests/test_letter_worker.py tests/test_letter_worker_candidate.py
```

此前旧版过滤模式的演练记录保留如下。2026-12-29 上述 11 个文件 **158 项通过**。常规讨论 120 条加游戏边界语句 24 条，合成样例下误拦 0/144。另有仓库外的自编候审草案，评估记录仅存私有目录。样本结果无法代表实际玩家发言。未执行正式词表授权、真实账号授权、联网请求、付费调用、生产数据库访问或功能启用。
