package com.projectsnow.mobile

import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.ComponentName
import android.content.Context
import android.os.Handler
import android.os.Looper
import android.os.PersistableBundle
import android.text.format.DateFormat
import android.webkit.CookieManager
import androidx.core.content.edit
import org.json.JSONObject
import java.util.Date
import java.util.UUID
import java.util.concurrent.Executors

internal data class MailScope(
    val owner: String, val session: String, val expires: Long, val after: Long, val generation: String
)

/** Read-only delivery for an already approved account line. Nothing here
 * can confirm a grant, start a conversation or extend an expiry. */
internal class AccountLetterSchedule(context: Context) {
    private val app = context.applicationContext
    private val prefs = app.getSharedPreferences("account-letters-v1", Context.MODE_PRIVATE)
    private val jobs get() = app.getSystemService(JobScheduler::class.java)
    private val inbox get() = PhoneInbox(app)
    val enabled get() = prefs.contains("session")
    val due get() = prefs.getLong("due", 0L)
    private val scope get() = prefs.getString("session", null)
    private val expires get() = prefs.getLong("expires", 0L)
    private val generation get() = prefs.getString("generation", null)
    private val checked get() = prefs.getLong("checked", 0L)
    private val failures get() = prefs.getInt("failures", 0)
    private val silentUntil get() = prefs.getLong("silentUntil", 0L)

    fun confirm(args: JSONObject, now: Long = System.currentTimeMillis()): Boolean {
        if (args.length() != 4 || args.opt("v") != 1 || args.opt("owner") != inbox.owner) return false
        val current = InvitationClock(app).scope() ?: return false
        val on = args.opt("enabled") as? Boolean ?: return false
        val number = args.opt("expiresAt") as? Number ?: return false
        val until = number.toLong()
        if (number.toDouble() != until.toDouble() || until !in 0..9007199254740991L) return false
        if (!on) {
            if (until != 0L) return false
            clear()
            return true
        }
        // An account grant supersedes a pending device plan even when
        // permission to display Android notifications was never given.
        if (LetterSchedule(app).enabled) LetterSchedule(app).disable()
        if (InvitationClock(app).enabled) InvitationClock(app).clear()
        if (until <= now) { clear(); return false }
        if (scope != current || expires != until) {
            clear()
            prefs.edit(commit = true) {
                putString("session", current)
                putString("generation", UUID.randomUUID().toString())
                putLong("expires", until)
                putLong("due", now)
            }
        }
        refresh(now)
        return true
    }

    fun clear() {
        if (!enabled) return
        prefs.edit(commit = true) { clear() }
        inbox.dismissLetters()
        runCatching { jobs.cancel(ID) }
        InboxSession.changed()
    }

    fun checkpoint(now: Long = System.currentTimeMillis()): MailScope? {
        val session = scope ?: return null
        if (expires <= now || session != InvitationClock(app).scope()) { clear(); return null }
        val status = BackgroundStatus(app)
        if (!inbox.enabled || !status.allowed || !status.enabled) return null
        // Existing installations may already have a cursor. Assign it a local
        // generation without resetting delivery or renewing the permission.
        val id = generation ?: UUID.randomUUID().toString().also { prefs.edit { putString("generation", it) } }
        return MailScope(inbox.owner, session, expires, prefs.getLong("after", 0L), id)
    }

    fun current(snapshot: MailScope): Boolean = snapshot.generation == generation &&
        snapshot.expires > System.currentTimeMillis() && snapshot.session == InvitationClock(app).scope() &&
        inbox.enabled && BackgroundStatus(app).let { it.enabled && it.allowed }

    /** The foreground service may shorten a normal interval only. Its
     * deadline never overwrites the persisted system job's fallback time. */
    fun deadline(accelerated: Boolean, now: Long): Long {
        val quiet = inbox.quiet()
        val next = when {
            failures > 0 -> due
            due <= 0 || due > now + MessageJob.INTERVAL -> now
            accelerated && prefs.getBoolean("regular", false) -> minOf(due, checked + FAST_INTERVAL)
            else -> due
        }
        val resume = if (quiet.includes(now)) quiet.resumes(now) else 0L
        return maxOf(next, resume, silentUntil).coerceAtMost(expires)
    }

    fun description(now: Long = System.currentTimeMillis()): String {
        val status = BackgroundStatus(app)
        if (!enabled || expires <= now) return "账号来信许可已过期"
        if (scope != InvitationClock(app).scope()) return "账号来信等待重新登录"
        if (!inbox.enabled || !status.enabled) return "账号来信已暂停手机检查"
        if (!status.allowed) return "账号来信通知被系统拦截"
        val fast = InboxSession.accelerating(generation)
        val at = deadline(fast, now)
        val format = DateFormat.getTimeFormat(app)
        val last = if (checked > 0) "上次检查 " + format.format(Date(checked)) + " · " else ""
        val next = when {
            inbox.quiet().includes(now) || silentUntil > now -> "免打扰中"
            failures > 0 -> "检查未完成，等待重试"
            at >= expires -> "许可到期前无下次检查"
            at <= now -> "等待后台联网检查"
            else -> "预计 " + format.format(Date(at)) + " 后检查"
        }
        return "账号来信 · $last$next"
    }

    fun refresh(now: Long = System.currentTimeMillis(), force: Boolean = false) {
        if (!enabled) return
        if (checkpoint(now) == null) {
            runCatching { jobs.cancel(ID) }
            return
        }
        val next = deadline(false, now)
        if (next != due) prefs.edit { putLong("due", next) }
        runCatching {
            if (!force && jobs.getPendingJob(ID)?.extras?.getLong(InvitationClock.DUE) == next) return
            jobs.schedule(JobInfo.Builder(ID, ComponentName(app, AccountLetterJob::class.java))
                .setPersisted(true)
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setMinimumLatency((next - now).coerceAtLeast(0L))
                .setBackoffCriteria(RETRY, JobInfo.BACKOFF_POLICY_EXPONENTIAL)
                .setExtras(PersistableBundle().apply { putLong(InvitationClock.DUE, next) })
                .build())
        }
    }

    // The service must respect failures observed by JobScheduler and vice
    // versa, including after process death or repeated taps on Start.
    fun defer(snapshot: MailScope, systemJob: Boolean, now: Long = System.currentTimeMillis()) {
        if (snapshot != checkpoint(now)) return
        val attempts = failures.coerceIn(0, 8)
        val wait = (RETRY shl attempts).coerceAtMost(5 * 3600000L)
        prefs.edit(commit = true) {
            putInt("failures", attempts + 1)
            putBoolean("regular", false)
            putLong("due", (now + wait).coerceAtMost(expires))
        }
        // A failed Job already asked Android for exponential backoff.
        if (!systemJob) refresh(now, force = true)
    }

    fun finish(snapshot: MailScope, permit: LetterPermit?, page: LetterBatch?, now: Long = System.currentTimeMillis(),
               verifiedSession: String? = null) {
        if (snapshot != checkpoint(now)) return
        if (permit == null || permit.until != snapshot.expires || permit.until <= now) { clear(); return }
        val notifications = inbox
        val quiet = notifications.quiet()
        val blocked = quiet.includes(now) || permit.hours.includes(now)
        val seen = prefs.getString("events", "").orEmpty().split(' ').filter(String::isNotEmpty).toMutableSet()
        var after = snapshot.after
        var failed = false
        if (!blocked && !MessageJob.visible && page != null) {
            val read = notifications.acknowledgedLetters(snapshot.session, verifiedSession)
            for (item in page.items) {
                if (item.seq <= after) return
                val message = item.arrival
                if (item.event !in seen && !read(message) && !permit.hours.includes(message.at) &&
                    notifications.eligible(listOf(message), now).isNotEmpty() &&
                    !notifications.deliverLetter(item, snapshot, now)) {
                    failed = true
                    break
                }
                seen.add(item.event)
                after = item.seq
            }
        }
        val next = when {
            blocked -> maxOf(quiet.resumes(now), permit.hours.resumes(now))
            failed -> now + RETRY
            page?.more == true -> now + 30000L
            else -> now + MessageJob.INTERVAL
        }
        // Commit both the cursor and the hashed receipts after delivery.
        prefs.edit(commit = true) {
            putLong("after", after)
            if (!blocked && page != null && !failed) putLong("checked", now)
            putBoolean("regular", !blocked && !failed && page?.more == false)
            putInt("failures", if (failed) 1 else 0)
            putLong("silentUntil", if (blocked) permit.hours.resumes(now) else 0L)
            putString("events", seen.toList().takeLast(256).joinToString(" "))
            putLong("due", next.coerceAtMost(expires))
        }
        refresh(now, force = true)
    }

    companion object {
        const val ID = 64125
        const val FAST_INTERVAL = 5 * 60000L
        private const val RETRY = 120000L
    }
}

internal interface AccountMailSource {
    fun mailSession(cookie: String, owner: String): String?
    fun background(cookie: String, session: String): LetterPermit?
    fun letters(cookie: String, session: String, after: Long): LetterBatch
    fun stop()
}

/** Both callers use the same bounded GET-only reader. Ownership changes on
 * the main thread. Keep the slot until a cancelled network read has exited. */
internal class AccountLetterRead(
    context: Context, private val source: (Context) -> AccountMailSource = ::PhoneRequest
) {
    private val app = context.applicationContext
    private val worker = Executors.newSingleThreadExecutor()
    private val handler = Handler(Looper.getMainLooper())
    private val schedule = AccountLetterSchedule(app)
    @Volatile private var active: AccountMailSource? = null

    fun start(generation: String? = null, done: (Boolean) -> Unit = {}): Boolean {
        if (MessageJob.visible || running || worker.isShutdown) return false
        val now = System.currentTimeMillis()
        val before = schedule.checkpoint(now) ?: return false
        val systemJob = generation == null
        if (!systemJob && generation != before.generation) return false
        if (schedule.deadline(!systemJob, now) > now) {
            if (systemJob) handler.post { schedule.refresh(force = true) }
            return false
        }
        val login = PhoneRequest.session(CookieManager.getInstance().getCookie(Portal.SITE + "/")) ?: return false
        if (digest(before.owner + "|" + login) != before.session) return false
        val visit = MessageJob.visibilityEpoch
        val client = source(app)
        active = client
        running = true
        worker.execute {
            var retry = false
            var permit: LetterPermit? = null
            var batch: LetterBatch? = null
            var verifiedSession: String? = null
            fun current() = active === client && !MessageJob.visible && visit == MessageJob.visibilityEpoch &&
                schedule.current(before)
            try {
                val sid = if (current()) client.mailSession(login, before.owner) else null
                if (sid != null && current()) {
                    verifiedSession = sid
                    val status = client.background(login, sid)
                    if (status != null && status.until == before.expires && status.until > System.currentTimeMillis()) {
                        permit = status
                        if (!status.hours.includes(System.currentTimeMillis()) && current()) {
                            batch = client.letters(login, sid, before.after)
                            // A revoke can race the read. Recheck permission
                            // before posting any notification from this page.
                            if (batch.items.isNotEmpty() && current()) permit = client.background(login, sid)
                        }
                    }
                }
            } catch (failure: Exception) {
                retry = failure !is StatusFailure || failure.status !in setOf(401, 403, 404, 409)
                permit = null
            }
            handler.post {
                running = false
                val cancelled = active !== client
                val valid = current() && before == schedule.checkpoint()
                active = null
                // Finish before replacing the OS job with the same id.
                if (!cancelled) done(valid && retry)
                when {
                    !valid -> schedule.refresh()
                    retry -> schedule.defer(before, systemJob)
                    else -> schedule.finish(before, permit, batch, verifiedSession = verifiedSession)
                }
                BackgroundStatus(app).refresh()
            }
        }
        return true
    }

    fun cancel() {
        val request = active
        active = null
        if (request != null) Thread { request.stop() }.start()
    }

    fun close() {
        cancel()
        worker.shutdown()
    }

    companion object {
        var running = false
            private set
    }
}

/** One bounded page per wake. Network constraints survive reboot. Returning
 * to the foreground hands delivery back to the ordinary website reader. */
class AccountLetterJob : JobService() {
    private val reader by lazy { AccountLetterRead(this) }

    override fun onStartJob(params: JobParameters): Boolean {
        BackgroundStatus(this).honorUserStop()
        return reader.start { retry -> jobFinished(params, retry) }
    }

    override fun onStopJob(params: JobParameters): Boolean {
        reader.cancel()
        return !MessageJob.visible && AccountLetterSchedule(this).checkpoint() != null
    }

    override fun onDestroy() {
        reader.close()
        super.onDestroy()
    }
}
