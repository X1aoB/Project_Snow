# 小吉终端 2.1.0 取数、模型调用与回执

2026-12-29，供负责人和 Claude 复核。以下为隔离候选的实际路径。自动互动、真实天气、世界圈和后台托管仍按[候选开关](../../ops/candidate-flags/2.1.0.env)及单独授权运行。没有改生产开关、价格、聊天总限额或模型识图资格。

## 哪些操作会消耗玩家的聊天额度

| 操作 | 数据来源 | 额外聊天模型请求 |
| --- | --- | --- |
| 取日期、当地时段、节日、节气、生日 | 站内[日历](../../backend/snow_app/occasion_calendar.py)、[时间](../../backend/snow_app/speech_time.py)和已审资料 | 0 |
| 查看角色位置、日程、同地点队友、抽取六位作者、定时、点赞 | 站内场景、已验证关系、[排期规则](../../backend/snow_app/heim_circle/plan.py) | 0 |
| 天气 | 未选城市按季节模拟。选城并启用时，[应用后端](../../backend/snow_app/heim_circle/weather.py)直接向 Open-Meteo 取当前天气代码及温度。无有效值就省略 | 0。写帖时使用的摘要计入那次文字输入 |
| 知识资料、人物关系和记忆读取 | 站内全文索引、向量服务、图谱和本地记录。内部向量计算仍占服务器算力，不使用玩家的模型密钥 | 0 |
| 读取模型列表 | 网页向本站请求目录。常规线路再由后端 GET 服务商的模型目录，同一凭证合并并发并缓存 10 分钟。订阅线路走现有配对通道 | 0。主动执行图文能力验证另计 |
| 刷新首页、时间线、通知、回执和用量，手动点赞、收藏、发帖或评论 | 站内接口或本地记录。世界圈仅玩家，按规则和人工审核，内容不发给模型 | 0。单独授权海姆自动互动后，定时任务或回应玩家可能在随后产生文字费用 |
| 海姆圈自动文字或单次邀请 | 通过校验、授权、预留和并发检查后，由玩家线路生成正文 | 每条最多 1 次实际请求。被拒、无有效正文或断线时不盲目重试 |
| 主动来信、聊天、摘要、识图、活动与群聊 | 玩家主动发起或明确授权的生成。多人发言、旧模式选人、必要的修复或参数适配按实际请求记录 | 按各自回执核对。语音合成也可能有单独服务费用 |

六位角色是每日排期人数。自发文字与回应玩家分开计数。选节省档时一天合计最多 10 次，标准档普通日最多 22 次、节日或生日最多 26 次，活跃档分别为 46 和 54 次。三档均受共享额度和可用条件限制。邀请另计，滚动 24 小时最多 20 次。仅选档、排期、查资料和预留名额不会预先扣掉模型用量。见[额度和回执](heim-circle.md)。

## 成本保护

- [选题和引用](../../backend/snow_app/heim_circle/topics.py)仅为天气帖及相关讨论准备天气。其他帖的天气内容不会触发查询。同一原帖、本人近况和回复目标按实际来源去重。先验证海姆圈归属再去重。
- [群聊](../../backend/snow_app/group_generation.py)和小聚仅在同一轮、同一仓库、相同展开查询下复用[两路原始排名](../../backend/snow_app/public_repository.py)。各发言人的证据权限仍单独检查。退出或取消后清空，迟到任务不能重启该轮检索。
- [公共请求参数](../../backend/snow_app/openai_completion.py)只允许生成所需的字段。聊天、来信、活动和圈子不传搜索工具、插件、额外请求体或联网开关。站内资料缺失时不让模型代查，也不把私聊、圈子正文或 Key 拼成搜索查询。独立的本机管理员工具探测不受此规则替代。
- [服务商适配](../../backend/snow_app/public_providers.py)使用本站实际派发次数核对调用数，保留可用的词元数和未知状态。生成请求已发出却没有可靠结果时只查原回执，不能据此认定零收费。
- 部分服务商可通过型号直接加入搜索，例如 [OpenRouter 的联网后缀](https://www.openrouter.ai/docs/guides/features/plugins/web-search)。[目录](../../backend/snow_app/model_catalogue.py)和[网页](../../public_frontend/ui/line.js)不自动推荐可识别的联网型号。只有这类候选时提示手动确认。已有线路不改写。无法保证任意中转站内部路由、收费方式或未标记的型号不会附加服务。
- 天气接口有独立的[用量限制](https://open-meteo.com/en/pricing)。缓存按城市和进程共享 3 小时，失败后冷却 30 分钟，超过 6 小时或相对任务时间过新的观测作废。进程重启或多实例需另算，不能按全站每城仅一次估算。见[天气与输入长度](heim-content.md)。

## 验证方式与边界

仅使用合成账号、临时数据库、模拟 HTTP 和隔离浏览器。未触发真实模型、天气服务或真实玩家账单。30 个同城并发查询发出 1 次模拟天气请求，聊天额度不变。随后写一条天气帖只发 1 次普通生成请求，查询回执及时间线均不追加。日程帖无需取天气。两位角色在同一轮查询相同资料时只做一次全文检索、一次向量计算和一次向量库查询。相同输入下的不同用户或不同轮次相互独立。

在 App 目录用项目的测试环境运行。真实 PostgreSQL 相关测试必须指向一次性隔离库。

~~~powershell
python -B -m pytest -p no:cacheprovider -q tests/test_heim_auto.py tests/test_heim_weather.py tests/test_heim_topics.py tests/test_group_retrieval_costs.py
python -B -m pytest -p no:cacheprovider -q tests/test_model_catalogue.py tests/test_backend_usage.py tests/test_public_request_recovery.py tests/test_proactive_message.py
python -B -m pytest -p no:cacheprovider -q tests/browser/test_line_receipts.py tests/browser/test_circle_features.py
python -B -m pytest -p no:cacheprovider -q tests/test_heim_auto_postgres.py tests/test_cross_device_cost_postgres.py
~~~
