package com.projectsnow.mobile

import android.app.job.JobInfo
import android.app.job.JobScheduler
import android.content.ComponentName
import android.content.Context
import android.content.SharedPreferences
import android.os.PersistableBundle
import androidx.core.content.edit
import org.json.JSONObject
import java.util.UUID

internal data class LetterPlan(val id: String, val at: Long) {
    val cancelled get() = id.isEmpty() && at == 0L
    fun within(now: Long) = !cancelled && at in (now - LATE)..(now + 130 * 60000L)
    fun allowedWindow(now: Long, local: Boolean) = if (local) !cancelled && at in 1..(now + 26 * 3600000L) else within(now)
    fun due(now: Long) = within(now) && at <= now

    companion object {
        const val LATE = 15 * 60000L
        private val uuid = Regex("[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
        fun parse(data: JSONObject): LetterPlan? {
            if (data.opt("v") != 1) return null
            val id = data.opt("planId") as? String ?: return null
            val time = data.opt("at") as? Number ?: return null
            val at = time.toLong()
            if (time.toDouble() != at.toDouble() || at !in 0..9007199254740991L) return null
            if (id.isEmpty() && at == 0L) return LetterPlan("", 0)
            return if (uuid.matches(id) && at > 0) LetterPlan(id, at) else null
        }
    }
}

/**
 * Main-thread state. Only the site knows the credential, original request,
 * spending cap and writer lock. A plan is not a grant. Reserve once, durably,
 * before JS can accept a request. No automatic retry after an uncertain result.
 */
internal class LetterSchedule(context: Context) {
    private val app = context.applicationContext
    private val prefs = app.getSharedPreferences("background-letters-v1", Context.MODE_PRIVATE)
    private val jobs get() = app.getSystemService(JobScheduler::class.java)
    private val status get() = BackgroundStatus(app)
    private val inbox get() = PhoneInbox(app)
    val enabled get() = prefs.contains("scope")
    val scope get() = prefs.getString("scope", null)
    private val binding get() = prefs.getString("binding", null)
    val local get() = binding != null
    // Existing installations have no paidAt. Their old time-limited consent
    // still needs the original reminder permissions and never upgrades itself.
    val paidAt get() = prefs.getLong("paidAt", 0L)
    val independent get() = enabled && local && paidAt > 0
    val confirmedHere get() = confirmedScope == scope
    val expires get() = prefs.getLong("expires", 0L)
    fun matches(access: LetterAccess) = binding == access.localGrant?.let(::digest) &&
        (expires == 0L || access.expiresAt == expires)
    val next get() = prefs.getString("plan", null)?.let { LetterPlan(it, prefs.getLong("at", 0L)) }
    /** A browser-side revoke that was requested after the live document went
     * away. The values are opaque hashes and an idempotency key only. */
    data class CloseRequest(val scope: String, val binding: String, val op: String)
    val closePending: CloseRequest?
        get() {
            val nextScope = prefs.getString("closeScope", null)
            val nextBinding = prefs.getString("closeBinding", null)
            val nextOp = prefs.getString("closeOp", null)
            return if (nextScope != null && nextBinding != null && nextOp != null)
                CloseRequest(nextScope, nextBinding, nextOp) else null
        }
    val pending get() = runCatching {
        next?.let { jobs.getPendingJob(ID)?.extras?.getLong(InvitationClock.DUE) == it.at } == true
    }.getOrDefault(false)
    val lastState get() = when {
        LetterRun.running -> "正在检查主动来信"
        prefs.contains("started") -> "上次检查中断，请打开终端核对"
        else -> prefs.getString("status", null)
    }

    /** Independent permission requires a fresh answer from this foreground page. */
    fun enable(expected: String, plan: LetterPlan, now: Long = System.currentTimeMillis(),
               access: LetterAccess = LetterAccess(), separate: Boolean = false): Boolean {
        if (separate && (access.localGrant == null || access.expiresAt <= now || access.recoverable != true ||
                access.reason != "ready" || enabled)) return false
        if (!access.permits(plan, now) || !plan.allowedWindow(now, access.localGrant != null) ||
            AccountLetterSchedule(app).enabled || plan.at <= now || expected != InvitationClock(app).scope() ||
            !separate && (!status.enabled || !status.allowed || !inbox.enabled) || seen(plan)) return false
        // The opt-in to a real check supersedes the informational timer.
        InvitationClock(app).clear()
        confirmedScope = expected
        val saved = prefs.edit().putString("scope", expected).remove("started").remove("status")
            .putString("binding", access.localGrant?.let(::digest))
            .putLong("expires", access.expiresAt)
            .apply { if (separate) putLong("paidAt", now) else remove("paidAt") }.commit()
        if (!saved || !offer(plan, now)) {
            disable()
            return false
        }
        return true
    }

    fun validScope(now: Long = System.currentTimeMillis()) = enabled && scope == InvitationClock(app).scope() &&
        (expires == 0L || expires > now) && !AccountLetterSchedule(app).enabled &&
        (independent || status.enabled && inbox.enabled && status.allowed)

    private fun cancel() {
        BackgroundReceiver.alarm(app, ALARM, ID, 0)
        if (!LetterRun.running) runCatching { jobs.cancel(ID) }
    }

    fun clear(): Boolean {
        confirmedScope = null
        val saved = prefs.edit().clear().commit()
        LetterRun.cancel()
        cancel()
        return saved
    }

    private fun removeActive(editor: SharedPreferences.Editor) {
        editor.remove("scope").remove("binding").remove("expires").remove("plan").remove("at")
            .remove("started").remove("status").remove("paidAt")
    }

    fun disable(): Boolean {
        confirmedScope = null
        val saved = prefs.edit().also(::removeActive).commit()
        LetterRun.cancel()
        cancel()
        status.refresh()
        return saved
    }

    /** Disable the native schedule and durably remember the exact browser
     * grant that still needs revocation. This is intentionally separate from
     * ordinary disable paths such as expiry or account switching. */
    fun requestClose(): CloseRequest? {
        val oldScope = scope
        val oldBinding = binding
        if (oldScope == null || oldBinding == null) {
            disable()
            return null
        }
        val previous = closePending
        val request = if (previous?.scope == oldScope && previous.binding == oldBinding) previous
            else CloseRequest(oldScope, oldBinding, UUID.randomUUID().toString())
        val saved = prefs.edit().apply {
            putString("closeScope", request.scope)
            putString("closeBinding", request.binding)
            putString("closeOp", request.op)
            removeActive(this)
        }.commit()
        confirmedScope = null
        LetterRun.cancel()
        cancel()
        status.refresh()
        return request.takeIf { saved }
    }

    fun closeMatches(access: LetterAccess): Boolean =
        closePending?.binding == access.localGrant?.let(::digest)

    /** Only a matching, durable revoke acknowledgement clears the marker. */
    fun acknowledgeClose(args: JSONObject): Boolean {
        val request = closePending ?: return false
        if (args.length() != 5 || args.opt("v") != 1 || args.optString("scope") != request.scope ||
            args.optString("binding") != request.binding || args.optString("op") != request.op ||
            args.optString("state") !in setOf("pending", "revoked", "mismatch")) return false
        if (args.optString("state") != "revoked") return true
        return prefs.edit().remove("closeScope").remove("closeBinding").remove("closeOp").commit()
    }

    fun offer(plan: LetterPlan, now: Long = System.currentTimeMillis()): Boolean {
        if (!enabled) return false
        if (scope != InvitationClock(app).scope()) { clear(); return false }
        if (interrupted()) return false
        if (plan.cancelled) {
            prefs.edit { remove("plan").remove("at") }
            cancel()
            if (!LetterRun.running) status.refresh()
            return true
        }
        if (!plan.allowedWindow(now, local) || expires != 0L && plan.at >= expires || seen(plan)) return false
        if (next != plan) {
            prefs.edit { putString("plan", plan.id).putLong("at", plan.at).remove("status") }
        }
        return restore(now)
    }

    fun restore(now: Long = System.currentTimeMillis(), force: Boolean = false): Boolean {
        if (!enabled) return false
        if (scope != InvitationClock(app).scope()) { clear(); return false }
        if (expires in 1..now || AccountLetterSchedule(app).enabled) { disable(); return false }
        if (!validScope(now)) {
            LetterRun.cancel()
            cancel()
            status.refresh()
            return false
        }
        if (LetterRun.running) return true // Never replace the active Job under its own id.
        if (interrupted()) return false
        val plan = next
        if (plan == null || !plan.allowedWindow(now, local) || seen(plan)) {
            if (plan != null) prefs.edit {
                remove("plan").remove("at")
                putString("status", "计划已过期，请回终端确认")
            }
            cancel()
            status.refresh()
            return false
        }
        if (plan.at > now) BackgroundReceiver.alarm(app, ALARM, ID, plan.at)
        val scheduled = !force && pending || runCatching {
            val job = JobInfo.Builder(ID, ComponentName(app, LetterJob::class.java))
                .setPersisted(true)
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setMinimumLatency((plan.at - now).coerceAtLeast(0L))
                .setExtras(PersistableBundle().apply { putLong(InvitationClock.DUE, plan.at) })
                .build()
            jobs.schedule(job) == JobScheduler.RESULT_SUCCESS
        }.getOrDefault(false)
        if (!scheduled) prefs.edit { putString("status", "系统未能安排后台检查") }
        status.refresh()
        return scheduled
    }

    fun wake(at: Long, now: Long = System.currentTimeMillis()) {
        if (next?.at == at && !LetterRun.running) restore(now, force = true)
    }

    // A process can die after the site accepted a paid request, even
    // between saving the next plan and acknowledging the previous one.
    // Preserve reservation hashes. Only the site can reconcile a receipt.
    private fun interrupted(): Boolean {
        if (LetterRun.running || !prefs.contains("started")) return false
        pauseUncertain()
        return true
    }

    /** Called only when Android cannot expose process exit history. */
    fun requireCurrentProcessConsent() {
        if (enabled && confirmedScope != scope && !interrupted()) {
            pauseUncertain("Android 10 无法确认上次停止原因，请重新开启后台主动来信")
        }
    }

    private fun pauseUncertain(message: String = "上次结果未确认，请回终端核对后重新开启") {
        confirmedScope = null
        prefs.edit(commit = true) {
            remove("scope").remove("binding").remove("expires").remove("plan").remove("at").remove("started")
            remove("paidAt")
            putString("status", message)
        }
        cancel()
        status.refresh()
    }

    private fun seen(plan: LetterPlan): Boolean =
        reserved(plan.id)

    internal fun reserved(id: String): Boolean =
        digest(id) in prefs.getString("reserved", "").orEmpty().split(' ')

    fun repairOnly(plan: LetterPlan, now: Long): Boolean = local &&
        (!plan.due(now) || inbox.quiet().includes(plan.at) || inbox.quiet().includes(now))

    fun eligible(plan: LetterPlan, now: Long): Boolean {
        val quiet = inbox.quiet()
        return !interrupted() && !MessageJob.visible && validScope(now) && plan.at <= now &&
            (local || plan.due(now) && !quiet.includes(plan.at) && !quiet.includes(now))
    }

    fun begin(plan: LetterPlan, now: Long): Boolean {
        if (next != plan || seen(plan) || !eligible(plan, now)) return false
        val id = digest(plan.id)
        val history = prefs.getString("reserved", "").orEmpty().split(' ').filter(String::isNotEmpty)
        val committed = prefs.edit().putString("reserved", (history.takeLast(255) + id).joinToString(" "))
            .putString("started", id).remove("plan").remove("at").remove("status").commit()
        if (committed) BackgroundReceiver.alarm(app, ALARM, ID, 0)
        return committed
    }

    fun complete(plan: LetterPlan, result: String) {
        if (!enabled) return
        val reserved = prefs.getString("started", null) == digest(plan.id)
        if (!reserved && next != plan) return
        if (reserved && result == "unknown") {
            pauseUncertain()
            return
        }
        val message = when (result) {
            "delivered" -> "来信已保存"
            "skipped" -> "本次未收到来信"
            "busy" -> "终端忙，请回到应用检查"
            "expired" -> "计划或授权已过期，请回终端确认"
            "unavailable" -> "请打开终端检查授权或网络"
            else -> "结果未确认，请回终端核对"
        }
        prefs.edit {
            if (reserved) remove("started")
            if (next == plan) remove("plan").remove("at")
            if (next == null || next == plan) putString("status", message)
        }
    }

    companion object {
        // Process-memory only. The persisted scope alone cannot prove
        // that Android 10 was not force-stopped since the previous check.
        private var confirmedScope: String? = null
        const val ID = 64123
        const val ALARM = "com.projectsnow.mobile.LETTER_DUE"
    }
}
