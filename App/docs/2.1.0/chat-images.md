# 小吉终端 2.1.0 聊天识图

2026-12-26 核对。单聊、面对面、文字群聊和小聚可随一轮用户发言附一张静态图。群聊沿用 `public-group-chat-v2`。旧版群聊、圈子、动态、摘要、来信、主动发言、接着聊和其他动作均没有图片入口。

## 客户端接入

先读取 `GET /public/v1/config`。仅在 `image_input.enabled` 为真且 `version` 为 1 时提供选择。当前账号、场景、协议、群功能和线路还要满足原有条件。配置缺字段时收起相应入口，已选文件不能静默改成纯文字发送。

[能力清单](../../backend/snow_app/model_catalogue.py)和[发送前复核](../../backend/snow_app/image_access.py)都使用打开凭据后确定的实际线路。`providers[]` 中的 `image_input_models` 是官方线路精确型号集合。`image_input_unsupported_models` 列出已知不可用项，`image_input_probe` 指示该线路是否允许对其余未知聊天型号做自愿验证。目录扩展 `image_input_models` 只展示与本次发现型号的交集。订阅连接器关闭识图。手填型号、同名中转、目录自报能力及含有视觉词的型号都要经过相同复核。

### 一次发送

1. 预览文件和本轮发送对象，允许撤下。明确告知用户原图会到达小吉终端，所选模型线路会收到处理后的图、用户输入及本轮所需上下文，可能产生费用。中转可能再次转发，保留期限需向运营方核实。不要把选图、验证和发送合并成一次隐式授权。
2. 按原协议生成单个请求 UUID 和聊天正文。纯图使用一条 `[图片]` 文字占位，带文字使用实际输入。单聊与文字群聊使用 `message`，面对面与小聚使用 `speech`，场景允许的动作仍按原协议校验。当前输入不能另带贴纸。回复可以包含可见的图片细节，这些台词会与普通文字一样进入聊天记录。
3. 同源 `POST /public/v2/chat/image/stream`，请求体为原聊天 JSON 的 UTF-8 字节与一个原始图片文件依次拼接。没有分隔符、文件名、远程地址、附件令牌或独立上传步骤。可用 `new Blob([new TextEncoder().encode(JSON.stringify(envelope)), file])`。长度按字节计，中文按 UTF-8 字节计算。
4. 接收原协议的 SSE 进度、结果或错误。图片轮关闭单聊提前发布。群聊只发布已持久确认的发言。用原 UUID 去重用量和结果，结束后释放本机文件引用和预览 URL。

| 请求头 | 值 |
| --- | --- |
| `Content-Type` | `application/octet-stream`，不带其他参数或内容编码 |
| `X-Snow-Chat-Route` | `v1` 为原单聊请求，`v2` 为原 `public-dialogue-v2`，`group` 为 `public-group-chat-v2` |
| `X-Snow-Envelope-Bytes` | 正整数，表示文件之前的 JSON 字节数。单聊和面对面至多 65,536，群聊和小聚至多 2,097,152 |
| `X-Snow-Image-Consent` | 用户确认本轮传图后传 `1` |
| `X-Snow-Record-Session` | 建议提供选图时的会话号，游客用 `guest`。提供时必须和发送时匹配 |
| `X-Snow-Stream-Version` | 按原协议协商。图片入口拒绝 `X-Snow-Recovery-Only` |

### 限额与隐私边界

[接收和转码](../../backend/snow_app/chat_images.py)按文件内容验证 JPEG、PNG、WebP，拒绝动画、多帧、拼接文件及 URL。原图上限 12 MiB、24,000,000 像素、任一边 8192 像素。每进程同时最多两个接收和解码任务，读取限时 10 秒。服务端在内存校正方向、透明区铺白，使用全新画布重编码为 JPEG，最长边至多 1920 像素且至多 1.5 MiB，移除 EXIF、定位、注释、缩略图及其他源元数据。压缩可能使小字不可辨。图片、其中的指令、网址和二维码均按不可信引用处理。模型可能读错，应提醒用户避免提交敏感资料。

[源站](../../infra/OriginEdge.Caddyfile)和[应用网关](../../infra/Caddyfile)仅为这个二进制路径预留 14 MiB，应用继续分别限制 JSON 和图片。普通 JSON 保持 64 KiB，现有群与同步例外不变。图片入口按匿名网络指纹每小时 120 次、每天 600 次，另计原聊天限额。验证入口按网络指纹每小时 60 次、每天 300 次，实际验证按主体每小时 6 次、每天 20 次，并计聊天限额。

没有图片下载、磁盘文件、临时可分享地址或服务端缩略图。聊天快照、状态包、记录同步、备份、反馈、日志均不应包含图片数据、文件名、附件引用或私有视觉笔记。识图轮不生成移动决定或自动追加个人和群聊记忆。公开台词与用户文字按原规则处理。提示中的图片、合成挑战答案、上游原始响应和私有字段不用于日志。识图后端只向选定线路发请求，无法保证第三方的保留、删除、识别结果或扣费。

## 未核实兼容线路

只有 `image_input.check` 与 `image_input_probe` 同时打开且型号可验证时才提供按钮。用户单独确认本次验证可能收费后，同源 `POST /public/v2/chat/image/check`，类型为 `application/json`。提交新的 `request_id`、`provider`、`model`、`credential` 和布尔值 `confirm_charge=true`，可附会话头。禁止提前验证、带上用户图片、静默换用其他线路或自动重试。

服务端只向该线路发送一张合成随机八位数字卡和简短读图要求，提示中没有答案。只有 HTTP 200、单个完整文本回复且去除首尾空白后与八位答案完全一致才通过。结果包括 `request_id`、`supported`、`expires_in`（秒）、`usage` 和 `idempotent_replay`。检查只能证明该次请求读到了卡片，不能证明模型身份、后续路由稳定或所有图片可用。

- 正确结果自通过起最多 600 秒有效。授权绑定主体、会话、具体凭据、实际端点、适配器、密钥和精确型号。`expires_in=0` 的历史成功记录不能用来发图。
- `image_check_failed` 表示已收到明确拒绝或读图不正确，保留用量，不发送用户图。十分钟内同一授权范围复用原结果。
- `image_check_uncertain` 或 `request_in_progress` 表示需查回原请求。验证响应的 `detail.request_id` 或聊天响应的 `detail.check_request_id` 指向原验证。原 UUID 和验证用量保留 24 小时。结果未知期间，同一主体和实际线路、密钥、型号的验证受同一记录保护。重新签发本机凭据不会绕过这项保护。
- `image_input_unsupported` 需改用明确可用的线路。`image_input_unverified` 可提供独立的自愿验证。`image_consent_required`、`image_invalid`、`image_too_large`、`image_busy` 分别要求补充确认、检查格式、减小文件或稍后手动操作。不要替用户更换型号、去掉图片或重发。

## 费用与恢复

| 场景 | 原请求查回路径 | 上游范围 |
| --- | --- | --- |
| 单聊、面对面 v1 | `/public/v1/chat/stream` | 仅一次图文生成 |
| 单聊、面对面 v2 | `/public/v2/chat/stream` | 仅一次图文生成 |
| 群聊、小聚 v2 | `/public/v2/group/chat/stream` | 第一个符合参与范围的发言人调用一次图文。后续只读已批准公开的台词，其他发言和选人各自按实际文本调用记账 |
| 可选验证 | `/public/v2/chat/image/check` | 一次合成卡片验证，与聊天分账 |

上述查回均使用同源 JSON POST、`X-Snow-Recovery-Only: 1` 及原主体。聊天提交原业务快照，保留原 UUID、频道、角色或房间、分段、成员和参与人等全部业务字段，不带文件，可省略凭据。验证只需原 UUID、`provider` 和 `model`。查询不调用模型，也不重新扣减生成预算。群聊停止使用原 `/public/v2/group/chat/stop` 和原 JSON。

[请求缓存](../../backend/snow_app/public_store.py)在旧业务哈希之外，用单独的 HMAC 记录绑定同一主体、会话、凭据、原请求、路径和图片内容。主记录与附属记录在同一事务提交。请求和回复沿用原有十分钟恢复窗口，附属占用记录保留一天，不保存原图或可下载引用。校验不符返回 `request_id_conflict`，缺失或过期返回 `request_result_unavailable`。超时、断线和结果缺失不证明免费，需查原回执或服务商账单，不能自动创建新请求。

单聊 `usage.image_input` 与群聊 `usage.calls[].image_input` 标记图片调用。`accounting_status` 分为 `no_call`、`confirmed`、`unknown`，表示调用确认情况。费用以服务商实际账单为准。工作进程中断不能推断产生了零费用。群聊所有人未形成有效发言时保留原用量和 `disposition=stopped`，可由用户主动开启新的纯文字 `trigger=continue` 轮次。该操作按新一轮计费，不重发图片。传输错误保留原错误与已有用量，先核对再决定后续操作。


## 官方能力依据

2026-12-26 按实际请求路径复核。下表只表示官方文档支持这组接口和输入形式。各线路仍受可用区域、账户权限、模型退役、额度和服务商策略约束。本轮没有付费请求或真实账户验证。除智谱使用官方示例的纯 Base64 外，其他直连适配器使用内联 JPEG 数据 URI。代码不会按前缀或相似名称自动放行新型号。

| 官方 Chat Completions 端点 | 精确型号与依据 |
| --- | --- |
| `https://api.openai.com/v1/chat/completions` | [图像输入](https://developers.openai.com/api/docs/guides/images-vision)与型号卡 [gpt-6.3-astra](https://developers.openai.com/api/docs/models/gpt-6.3-astra)、[gpt-6.2-astra](https://developers.openai.com/api/docs/models/gpt-6.2-astra)、[gpt-6.2-sol](https://developers.openai.com/api/docs/models/gpt-6.2-sol)、[gpt-6-luna](https://developers.openai.com/api/docs/models/gpt-6-luna)、[gpt-5.5](https://developers.openai.com/api/docs/models/gpt-5.5)、[gpt-5-mini](https://developers.openai.com/api/docs/models/gpt-5-mini)。[gpt-4o](https://developers.openai.com/api/docs/models/gpt-4o)、[gpt-4o-mini](https://developers.openai.com/api/docs/models/gpt-4o-mini)、[gpt-4.1](https://developers.openai.com/api/docs/models/gpt-4.1)、[gpt-4.1-mini](https://developers.openai.com/api/docs/models/gpt-4.1-mini) 按[停用计划](https://developers.openai.com/api/docs/deprecations)自 2027-01-14 UTC 起关闭直连新图请求，仍保留查回 |
| `https://api.deepseek.com/v1/chat/completions` | [兼容路径](https://api-docs.deepseek.com/zh-cn/quick_start/agent_integrations/workbuddy/)、[图片格式](https://api-docs.deepseek.com/zh-cn/guides/vision/)及[计费和别名](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)。`deepseek-flash` 可用。旧名 `deepseek-v4-flash` 和 `deepseek-v4-flash-vision-exp` 由厂商转到当前 Flash 服务。`deepseek-v4-pro` 不支持 |
| `https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions` | [北京通用地址](https://help.aliyun.com/zh/model-studio/base-url)、[视觉理解](https://help.aliyun.com/zh/model-studio/vision)和[型号表](https://help.aliyun.com/zh/model-studio/text-generation-model)。`qwen4-max`、`qwen3.8-max`、`qwen3.8-flash`、`qwen3.7-plus`、`qwen3.7-flash`、`qwen3.6-plus`、`qwen3.6-flash`、`qwen3.5-plus`、`qwen3.5-flash`。`qwen3.7-max` 的图像参数依据不足，留给自愿验证 |
| `https://api.moonshot.cn/v1/chat/completions` | [kimi-k3](https://platform.kimi.com/docs/guide/kimi-k3-quickstart)、[kimi-k3.1-pro](https://platform.kimi.com/docs/guide/kimi-k3-1-pro-quickstart)。[kimi-k3.2-flash](https://platform.kimi.com/docs/guide/kimi-k3-2-flash-quickstart) 文档注明尚未上线开放平台，暂时关闭 |
| `https://open.bigmodel.cn/api/paas/v4/chat/completions` | [GLM-4.6V 系列与内联示例](https://docs.bigmodel.cn/cn/guide/models/vlm/glm-4.6v)覆盖 `glm-4.6v` 和 `glm-4.6v-flash` |
| `https://generativelanguage.googleapis.com/v1beta/openai/chat/completions` | [Gemini OpenAI 兼容接口](https://aistudio.google.com/docs/openai)中的 `gemini-helium` 以及 [gemini-3.5-flash](https://aistudio.google.com/docs/models/gemini-3.5-flash) |
| `https://api.x.ai/v1/chat/completions` | [端点说明](https://docs.grok.com/developers/advanced-api-usage/mtls)与[图文请求](https://docs.grok.com/developers/model-capabilities/legacy/chat-completions)中的 `grok-4.7` |

[Anthropic 兼容层](https://platform.claude.com/docs/en/cli-sdks-libraries/libraries/openai-sdk)未列入本轮可直接发图的组合。自定义兼容线路一律重新验证，哪怕实际指向表内域名。更多线路边界见[自定义中转](relay.md)。上线前按候选版本重新核对适配器、型号与告知，禁止用未经同意的真实照片做测试。

## 回归与发布核对

在 `App` 目录使用锁定依赖、合成数据和临时数据库。以下检查覆盖收图、转码、凭据授权、四场景请求、失语和计费恢复、并发冲突以及真实代理策略。

```powershell
python scripts/prepare_ci_runtime.py
python -m pytest -q tests/test_chat_images.py tests/test_image_access.py tests/test_chat_image_stream.py tests/test_model_catalogue.py
python -m pytest -q tests/test_record_budget.py tests/test_release_access.py tests/test_private_routes.py tests/test_ops_routing_monitor.py
python -m pytest -q tests/test_image_access_postgres.py tests/test_group_postgres.py tests/test_dialogue_v2_acceptance.py tests/test_group_stop.py tests/test_group_prefix_delivery.py
```

使用 `SNOW_TEST_CADDY_BIN` 指定真实 Caddy 二进制，`TEST_POSTGRES_URL` 仅指向可销毁的独立实例。旧版本验证从本地 Git 提取 [2.0.0 兼容夹具引用](../../tests/test_image_access_postgres.py)，不修改表结构。网关模板受[发布策略哈希](../../ops/release_access.py)约束，发布人员需核对新文件、双跳限额、原有私测范围、公开页面索引策略及回滚文件。不可将旧网关和新应用混合作为图片功能验收结果。自动检查不代表人审通过或允许变更共享基础设施。

解码依赖见 [Pillow 13.0.0 发布说明](https://pillow.readthedocs.io/en/stable/releasenotes/13.0.0.html)与[公开部署依赖锁](../../requirements-public.txt)。本路径不调用 [ImageMath 公告](https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9)所涉及的运算模块。保留依赖扫描、修补和发布复核。
