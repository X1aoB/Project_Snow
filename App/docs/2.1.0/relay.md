# 小吉终端 2.1.0 兼容线路与模型来源

2026-12-26。核对范围为仓库实现、合成 HTTP 响应和隔离数据库。玩家已复现“能选模型，不能聊天”。未取得该次失败的脱敏回执，未使用反馈者的 Key，具体原因仍待确认。

## 基础地址与请求路径

填写服务商提供的 HTTPS 基础地址。服务商写 `/v1`，就保留 `/v1`。以下例子都使用演示域名。系统保留自定义路径，去掉末尾斜线和一段完整的 `/chat/completions`。

| 输入 | 查询目录的 GET 路径 | 发起聊天的 POST 路径 |
| --- | --- | --- |
| `https://relay.example.com/v1/` | `/v1/models` | `/v1/chat/completions` |
| `https://relay.example.com/v1/chat/completions` | `/v1/models` | `/v1/chat/completions` |
| `https://relay.example.com/tenant/openai` | `/tenant/openai/models` | `/tenant/openai/chat/completions` |
| `https://relay.example.com` | `/models` | `/chat/completions` |

地址由[校验器](../../backend/snow_app/relay_url.py)处理，签发后封入凭据。使用凭据时按同一地址请求。仍要求 HTTPS、有效公网域名格式、默认端口，拒绝用户信息、查询、片段、IP 字面量、回环或内部后缀、越界路径和重复的完整聊天后缀。请求不跟随重定向。[出口规则](../../infra/egress-squid.conf)继续负责实际目的地址的网络限制。没有自动试探其它域名、路径或模型。

## 分步判断

| 阶段 | 能确认的事实 | 反馈或处理 |
| --- | --- | --- |
| 签发 `/public/v1/byok/session` | 通过输入和凭据保存校验 | `relay_url_invalid` 核对地址。签发成功时还没有向模型发消息 |
| 目录 `/public/v1/byok/models` | 服务商给出型号，或命中该凭据的短期缓存 | `provider_model_discovery_failed` 核对目录权限或手填确认过的聊天型号。空目录与无效响应分开。目录里的同名模型仍可能缺聊天权限 |
| 托管 `/public/v2/account/line` | 在同一条已托管线路上保存所选型号 | `hosted_model_too_long` 表示超过 160 个 Unicode 码点，原选择保留。161 至 200 个码点可用本机凭据原样发送。不要截断或替换型号。签发另一条托管线路会替换此前线路，需在切换前提示 |
| 单聊 `/public/v1/chat/stream`、`/public/v2/chat/stream` | 上游响应必须能解析成对话并通过角色与内容校验 | `provider_invalid_response` 表示上游响应格式不符，`upstream_invalid_response`、`role_guard_rejected` 表示生成内容未通过校验 |
| 群聊 `/public/v2/group/chat/stream` | 每次物理请求单独占用预算，最终结果需通过发言人及群聊结构校验 | `generation_validation` 或 `summary_validation`，保留已送达发言和实际调用回执 |

中转请求保留原型号以及 `messages`、`max_tokens`、`temperature`。提示词和本地校验约束对话结构，不强制未知中转支持 `response_format`。同名模型不继承官方推理、流式或识图参数。只有启用参数适配、有剩余预算且第一次 HTTP 400 的结构化错误明确指向在用的可修正参数时，才允许一次有记录的参数修正。不会从错误正文猜测。已收到的完整回复仍走既有内容校验及对应预算。

[单聊](../../backend/snow_app/mvp_service.py)与[群聊适配器](../../backend/snow_app/public_providers.py)共用[中转响应解析](../../backend/snow_app/relay_completion.py)。单聊和异步调用分别保留 4 MiB、2 MiB 上限。中转主动返回事件流时，先在上限内读完，再按首个候选的结束标记和可见文本校验。不会提前发布片段或展示推理字段。计数由本地请求预算和上游可验证的数字用量构成。

| 错误码 | 排查方向 |
| --- | --- |
| `provider_credential_rejected`、`provider_region_unavailable` | 凭据被拒，或明确的区域限制 |
| `provider_model_unavailable`、`provider_parameter_rejected` | 所选型号或权限受限，或接口拒绝请求参数 |
| `provider_endpoint_unavailable`、`provider_redirect_rejected` | 核对基础路径、HTTP 方法及服务商提供的直接入口 |
| `provider_quota_exhausted`、`provider_rate_limited` | 分别核对余额、可用范围与频率限制 |
| `provider_network_error`、`provider_timeout`、`provider_unavailable`、`provider_request_failed` | 可能已计费，先对账 |
| `provider_stream_incomplete`、`provider_response_too_large`、`provider_invalid_response` | 返回内容不完整、过大或不可解析，禁止自动补发 |

**回执查询**　保留原始请求 ID 和业务快照，在原接口发送 `X-Snow-Recovery-Only: 1`。两版单聊与群聊均可省略凭据。服务端只查相同主体、相同请求 ID、相同业务内容的回执。换账号或改动快照会冲突。410 表示此时查不到可用回执，无法据此排除已扣费或稍后才到达的结果。再次查询沿用原快照。用户明确决定新发时才创建新请求。

## 对照 iOS 中国大陆线路取证单

对应[上架材料台账](ios-china.md)和[隐私与双端验收](ios-acceptance.md)。下表列出[固定适配器](../../backend/snow_app/public_providers.py)中的直接接收地址和[公开参数配置](../../backend/snow_app/model_capabilities.py)中的模型来源。数量按本次仓库默认参数开关统计。实际候选启用项以 `/public/v1/config` 的 `providers` 为准，`model_profiles` 只说明参数配置。每个用户实际可选的型号来自所选线路的目录或手工填写。访问权限、处理地域、模型实际版本、备案与授权均需另行核实。

| 代码中的服务商 | 直接接收域名与前缀 | 已配置的公开文本型号举例 | 配置数 |
| --- | --- | --- | --- |
| OpenAI | `api.openai.com/v1` | `gpt-4o` | 30 |
| DeepSeek | `api.deepseek.com/v1` | `deepseek-v4-pro` | 3 |
| 阿里云百炼 | `dashscope.aliyuncs.com/compatible-mode/v1` | `qwen-plus` | 26 |
| 智谱 | `open.bigmodel.cn/api/paas/v4` | `glm-4.7` | 4 |
| Moonshot | `api.moonshot.cn/v1` | `kimi-k2.6` | 3 |
| Anthropic Claude | `api.anthropic.com/v1` | `claude-sonnet-4-5` | 6 |
| xAI Grok | `api.x.ai/v1` | `grok-3` | 6 |
| Google Gemini | `generativelanguage.googleapis.com/v1beta/openai` | `gemini-2.5-pro` | 7 |

- **文本和上下文**　后端以玩家选定线路的凭据查询目录。生成时再发送模型名、系统提示、必要的角色上下文及用户当前输入等。自定义兼容站会接收凭据及请求内容。仅凭站点地址和返回的型号无法确认实际运营主体、转发链、最终接收者或数据留存。不同接收方和用途分别核实告知、同意及撤回。
- **本机与托管**　[本机凭据](../../backend/snow_app/public_security.py)绑定浏览器身份，按配置到期，可从 `/public/v1/byok/revoke` 作废。选择[账号托管](../../backend/snow_app/accounts/store.py)并同意托管条款时，服务端加密存储凭据及中转基础地址。账号内由[线路视图](../../backend/snow_app/accounts/routes.py)提供厂商、型号、期限及限本账号使用的句柄，其他设备看不到原 Key。移除或撤回后检验旧句柄失效。[来信](../../backend/snow_app/hosted_letters.py)另核许可，恢复线路不能自动授予后台调用权。
- **临时配对**　[订阅连接器](../../backend/snow_app/public_subscription.py)由单独开关控制，以连接器报告的实时目录和预检为准。配对身份、断开失效和异机不可复用需单独验收。
- **识图**　[官方清单与识图协议](chat-images.md)按实际端点、线路和精确型号复核。缺失的 `image_input_models` 按空数组处理。中转线路和未核实的兼容聊天型号需在用户单独确认可能收费后通过合成图验证。目录自报能力、名称包含视觉词、与官方重名均不能打开权限。
- **语音**　[声音库](../../backend/snow_app/voice_draw/library.py)、[音色路由](../../backend/snow_app/voice_draw/routes.py)及[厂商适配](../../backend/snow_app/voice_draw/vendor.py)单独受控。代码目标为阿里云百炼，音色登记调用 `voice-enrollment`，合成目标为 `qwen-audio-3.1-tts-plus`。参考录音、审核查询、试听与朗读台词、音色删除分别核实。合成音频本机缓存、账号托管的音色选择和厂商保存的音色分开验证。上游收费和保留期需取得对应版本的依据，结果不明时先查询。本轮没有启用或调用语音。

候选提审前，W08 逐个实际组合补齐运营方、转发链、精确模型和版本、处理地域、用途及数据种类、保留和删除、收费、备案或登记、公示、授权或协议、同意界面版本、证据编号、有效期与复核人。中转站首次签发仅回传主机名，账号恢复的线路视图没有域名或完整路径，还需核对换机时如何让用户确认接收方。当前没有原件或实机验收回执。仓库核对和模拟测试不能代替人工验收。

## 中转意外回显密钥

若上游把当前密钥放进返回的型号名，服务会在缓存和展示目录前去掉该条目。剔除后没有可用型号时，提示目录请求失败。若聊天结果回显当前密钥，丢弃该回答，不把它写入消息、回查正文或错误提示。已发出的调用可能收费，保留原请求的调用次数及能核实的数字用量，不能据此自动再发。若上游没有提供可靠用量，按未知处理。

[后端用例](../../tests/test_relay_privacy.py)用合成凭据检查目录、普通文本、结构化内容、转义、分片、图片、旧版和新版群聊及回执。另用[手机浏览器](../../tests/browser/test_phone_relay.py)实际打开接入页和型号列表。上游中断或回显时，确认提示、重新输入、正常发新消息、刷新、浏览器存储和调用次数。上游使用进程内模拟传输，页面只访问临时回环服务。

此防护处理当前密钥的意外回显，无法让不可信的中转站变得可信。请求本身须把密钥和相应内容交给所选中转站。请勿发送真实密钥、含密钥的截图或未脱敏的上游响应来报错。

## 离线证据与待测项

- [地址与边界](../../tests/test_relay_url.py)及[双路径模拟 HTTP](../../tests/test_relay_chat.py)核对路径、参数、目录与发言权限、拒绝分类、用量、流中断和群聊恢复。
- [公开接口](../../tests/test_relay_api.py)覆盖有效凭据签发、目录、单聊生成、旧快照无凭据恢复、迟到回执、冲突、未命中和过期。[账号路由](../../tests/test_account_routes.py)中的长度测试也通过[临时 PostgreSQL 测试入口](../../tests/test_accounts_sync_postgres.py)执行。没有修改数据库结构。
- [目录能力](../../tests/test_model_catalogue.py)验证未经核实的图片输入不会启用。公开 API、状态包和请求哈希保留原结构。
- 待获授权后用隔离测试身份验证受影响线路及选定型号。记录阶段、公开错误码、状态类别、是否收到完整流、实际请求次数与扣费核对结论。不要收集密钥、原始响应、聊天正文、账号、完整请求头、网络地址或私有型号标识。手机教程与托管切换仍需在实际客户端核对。
