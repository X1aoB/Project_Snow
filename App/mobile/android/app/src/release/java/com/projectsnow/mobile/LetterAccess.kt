package com.projectsnow.mobile

import org.json.JSONObject

/** Ephemeral, non-authoritative projection for the Android settings sheet.
 * It may prevent a check, but can never grant it or renew a line. */
internal data class LetterAccess(
    val recoverable: Boolean? = null,
    val expiresAt: Long = 0,
    val reason: String? = null,
    val localGrant: String? = null
) {
    fun permits(plan: LetterPlan?, now: Long): Boolean = plan != null && !plan.cancelled &&
        recoverable != false && (reason == null || reason == "ready") &&
        (expiresAt == 0L || expiresAt > maxOf(now, plan.at))

    fun description(plan: LetterPlan?, now: Long): String {
        val remaining = if (expiresAt > now) "授权剩余约 ${(expiresAt - now + 59999) / 60000} 分钟。" else ""
        val reasonText = when {
            reason == "login" -> "请先在「我的 → 账号与记录」登录。"
            reason == "expired" || expiresAt in 1..now -> "后台许可已过期，请在「通讯线路」重新确认。"
            reason == "quota" -> "可用额度不足，已暂停后台主动来信。"
            reason == "disabled" -> "请在「我的 → 聊天」开启「她们主动发消息」。"
            reason == "quiet" -> "当前处于主动消息免打扰时段。"
            reason == "line" -> "请先在「通讯线路」接通有效线路。"
            reason == "busy" -> "正在处理中，请稍后回来查看计划。"
            reason == "session" -> "当前会话无法独立恢复，请检查登录状态和线路保存期限。"
            reason == "consent" -> "尚未允许此线路在后台收件，请在「通讯线路」确认授权。"
            reason != null && reason != "ready" -> "当前无法确认线路授权，请回到「通讯线路」检查。"
            recoverable == false -> "当前许可只能在本页使用，切屏或锁屏后无法独立收件。"
            expiresAt > 0 && plan != null && plan.at >= expiresAt -> "下次计划在授权到期之后，需先重新确认。"
            recoverable == null -> "当前页面尚未确认能否独立收件，切屏或锁屏后可能收不到主动来信。"
            plan == null || plan.cancelled -> "暂无有效来信计划。"
            else -> "当前计划支持独立收件，执行前仍会核验账号、授权和额度。"
        }
        return remaining + reasonText
    }

    companion object {
        private val keys = setOf("v","planId","at","recoverable","expiresAt","reason","localGrant")
        private val reasons = setOf("ready","login","consent","line","session","quiet",
            "disabled","expired","quota","busy","unavailable")
        fun parse(args: JSONObject): LetterAccess? {
            if (args.keys().asSequence().any { it !in keys }) return null
            val durable = args.opt("recoverable")
            if (durable != null && durable !is Boolean) return null
            val expiry = args.opt("expiresAt") ?: 0L
            if (expiry !is Number || expiry.toLong() !in 0..9007199254740991L ||
                expiry.toDouble() != expiry.toLong().toDouble()) return null
            val reason = args.opt("reason")
            if (reason != null && (reason !is String || reason !in reasons)) return null
            val alias = args.opt("localGrant")
            if (alias != null && (alias !is String || Policy.ticket(alias).isEmpty() || reason != "ready" ||
                durable != true || expiry.toLong() <= 0L)) return null
            return LetterAccess(durable as? Boolean, expiry.toLong(), reason as? String, alias as? String)
        }
    }
}
