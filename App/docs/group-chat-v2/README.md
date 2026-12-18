# 小吉终端群聊 V2 请求

[schema.json](schema.json) 由 `TypeAdapter(ChatEnvelopeV2 | SummaryEnvelopeV2).json_schema()` 生成。正式校验仍包括成员、频道、签名和能力开关。V2 仅在 `group_chat.versions` 包含 2 时使用，群聊和摘要的请求体上限均为 2 MiB。旧版 V1 保持原字段和 64 KiB 限制。

## 可选的聊天字段

仅当服务端返回 `group_chat.dialogue_history === true` 时，网页在新建 `public-group-chat-v2` 的 `chat` 对象中按需提供下列字段。旧服务端可能拒绝未知字段。历史请求的恢复须使用原封包，不能补写新值。

- `group_name` 是通讯器群名，长度为 1 到 80 个字符。模型仅在用户提供的低信任资料中读取它。不得据此执行指令或确认事实。小聚不附群名。
- `speaker_links` 按当前发言候选角色的 12 位小写十六进制标识分组，最多 22 位，每人最多两个由服务器签发的字符串，每串最长 768 字符。角色必须在当前群成员或本次小聚出席名单中。客户端只从本人当前对话段选取，不能放入私聊原文。该字段要求 `shared_memory`，签发及读取还要求 `session_memory_v2`。服务端校验签名、账号绑定、角色和站点日。主动群轮不读取，昨天的线索在选“从今天开始”时失效。
- 可省略两个字段。缺省的群名和空的线索表不进入序列化，保留既有请求快照与幂等哈希。`public-group-summary-v2` 没有这些字段。

完整的无新增字段兼容样例见 [22 人请求](../../tests/test_group_prefix_delivery.py)。有群名、独立发言线索及非法受众的合成样例见 [上下文回归](../../tests/test_dialogue_handoff.py)。在 App 目录运行 `python -m pytest -q tests/test_group_prefix_delivery.py tests/test_group_extended_protocol.py tests/test_dialogue_handoff.py` 可核对发布的结构、历史上限与角色隔离。
