# 小吉终端群聊 V2 请求

[schema.json](schema.json) 由 `TypeAdapter(ChatEnvelopeV2 | SummaryEnvelopeV2).json_schema()` 生成。正式校验仍包括成员、频道、签名和能力开关。V2 仅在 `group_chat.versions` 包含 2 时使用，群聊和摘要的请求体上限均为 2 MiB。旧版 V1 保持原字段和 64 KiB 限制。

## 可选的聊天字段

仅当服务端返回 `group_chat.dialogue_history === true` 时，网页在新建 `public-group-chat-v2` 的 `chat` 对象中按需提供下列字段。旧服务端可能拒绝未知字段。历史请求的恢复须使用原封包，不能补写新值。

- `group_name` 是通讯器群名，长度为 1 到 80 个字符。模型仅在用户提供的低信任资料中读取它。不得据此执行指令或确认事实。小聚不附群名。
- `speaker_links` 按当前发言候选角色的 12 位小写十六进制标识分组，最多 22 位，每人最多两个由服务器签发的字符串，每串最长 768 字符。角色必须在当前群成员或本次小聚出席名单中。客户端只从本人当前对话段选取，不能放入私聊原文。该字段要求 `shared_memory`，签发及读取还要求 `session_memory_v2`。服务端校验签名、账号绑定、角色和站点日。主动群轮不读取，昨天的线索在选“从今天开始”时失效。
- `worn_looks` 按角色标识列出本次所穿的装束，最多 22 位，仅在 `wardrobe.worn_looks === true` 时发送。规则见[穿着字段](../worn-looks-backend.md)。
- 上述字段都可省略。缺省的群名和空的线索表不进入序列化，保留既有请求快照与幂等哈希。`public-group-summary-v2` 没有这些字段。

完整的无新增字段兼容样例见 [22 人请求](../../tests/test_group_prefix_delivery.py)。有群名、独立发言线索及非法受众的合成样例见 [上下文回归](../../tests/test_dialogue_handoff.py)。在 App 目录运行 `python -m pytest -q tests/test_group_prefix_delivery.py tests/test_group_extended_protocol.py tests/test_dialogue_handoff.py` 可核对发布的结构、历史上限与角色隔离。

## 核对群聊和小聚的失败记录

玩家点“看看结果”或在小聚回忆里点“核对本轮结果”时，客户端沿用 V1 或 V2 原请求快照，移除凭据，同时发送 `X-Snow-Recovery-Only: 1` 和 `X-Snow-Group-Terminal: 1`。仅当同一主体和请求摘要的已完成记录确认为服务商失败、没有待交付发言且有调用回执时，服务端才在原 5xx 响应的 `detail` 中返回 `group_terminal` 和 `usage`。标记包含原协议、群、频道和小聚标识，与 `detail.request_id` 一起核对。首次请求、旧版回查、摘要和处理中结果均不返回该标记。

玩家明确确认后，本机只把对应记录收为旧版已有的 `expired`，保留本轮消息、原请求、错误和费用回执。费用仍可能待核对，玩家另发新消息会创建新请求，可能另行计费。取消、切换会话或账号、刷新均不保存本次确认权限。流程不重发原请求，也不补生成已有的部分发言。

旧版服务端没有标记时不显示确认操作。对于已记录此类服务商错误、调用或部分发言的轮次，若随后回查发现缓存缺失或费用明细冲突，继续保留原记录等待核对。合成回归见 [服务端错误回查](../../tests/test_group_terminal_failure.py)、[本机费用与状态保护](../../public_frontend_src/tests/group-terminal.test.mjs) 和 [手机端主动确认](../../tests/browser/test_group_terminal.py)。
