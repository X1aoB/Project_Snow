"""The version and the complete public text change together."""
from ..accounts.routes import problem

VERSION = "world-rules-1"
DIRECT_VERSION = "world-rules-2"
_COMMON = """世界圈发言规则

世界圈里的内容，所有登录玩家都能看到。昵称、标题、正文和评论都要遵守下面的规则。

不能发布：
1. 涉政内容：时政讨论、国家领导人、政治事件、政治口号和影射。
2. 色情低俗内容：露骨描写、性暗示、招嫖和色情引流。涉及未成年人的，一次就永久禁言。
3. 暴力血腥、恐怖，以及教唆伤害自己或他人的内容。
4. 赌博、毒品、诈骗、外挂、代充和账号买卖。
5. 辱骂、骚扰、歧视、挂人和引战。
6. 自己或别人的真实姓名、电话、住址、微信、QQ 等个人信息。
7. 广告、外部链接、刷屏，以及冒充官方或管理员。
8. 谣言，以及没有可靠来源的灾情、疫情和警情。
9. 未经允许搬运别人的作品。

违规会怎样：
"""
TEXT = _COMMON + """- 发布前会自动检查，没通过的内容发不出去。
- 一般违规：第一次删除内容并警告，第二次禁言 7 天，第三次起禁言 30 天或永久。
- 涉政、色情和违法内容：第一次就会禁言，情节严重的永久禁言。
- 如果觉得处理有误，可以申诉一次。
- 看到违规内容请点「举报」，不要转发。"""
DIRECT_TEXT = _COMMON + """- 帖子和评论直接发布，所有登录玩家可见。请在发送前保护好个人信息。
- 看到违规内容请点「举报」。举报仅供站长查看，不会自动隐藏内容或处罚发言人。
- 站长可在发布后移除违规内容、警告或禁言。如果觉得处理有误，可以申诉一次。"""


def _version(tx):
    return DIRECT_VERSION if tx.direct else VERSION


def accepted_ms(tx):
    return tx.query("""SELECT accepted_ms FROM acct_world_acceptance
        WHERE account_id=:account AND version=:version""",
        account=tx.account, version=_version(tx)).scalar_one_or_none()


def accept(tx, payload):
    if not payload.accepted or payload.version != _version(tx):
        raise problem("world_rules_required", 409)
    tx.query("""INSERT INTO acct_world_acceptance (account_id,version,accepted_ms)
        VALUES (:account,:version,:now) ON CONFLICT DO NOTHING""",
        account=tx.account, version=payload.version, now=tx.now)


def view(tx):
    accepted = accepted_ms(tx)
    # Existing clients treat filter_ready as permission to start composing.
    return {"version": _version(tx), "text": DIRECT_TEXT if tx.direct else TEXT,
            "accepted": accepted is not None, "accepted_ms": accepted,
            "filter_ready": (tx.direct or tx.words is not None) and not (tx.read_only and tx.player)}
