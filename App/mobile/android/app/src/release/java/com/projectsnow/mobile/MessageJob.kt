package com.projectsnow.mobile

import android.app.Application
import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.ComponentName
import android.content.Context
import android.os.Handler
import android.os.Looper
import android.os.PersistableBundle
import android.webkit.CookieManager
import java.util.concurrent.Executors

/** Best effort for an opted-in device after WebView stops. Persisted,
 * read-only checks with no record push or provider access.
 */
class MessageJob : JobService() {
    private val reader by lazy { InboxRead(application) }

    override fun onStartJob(params: JobParameters): Boolean {
        BackgroundStatus(this).honorUserStop()
        return reader.start { retry -> jobFinished(params, retry) }
    }

    override fun onStopJob(params: JobParameters): Boolean {
        reader.cancel()
        return !visible && PhoneInbox(this).checkpoint() != null
    }

    override fun onDestroy() {
        reader.close()
        super.onDestroy()
    }

    companion object {
        @Volatile internal var visibilityEpoch = 0L
        @Volatile internal var visible = false
            set(value) {
                if (field != value) visibilityEpoch++
                field = value
            }
        internal const val ID = 64121
        internal const val INTERVAL = 15 * 60 * 1000L
        internal const val DUE = "due"

        internal fun schedule(context: Context, due: Long, now: Long = System.currentTimeMillis()) = runCatching {
            val jobs = context.getSystemService(JobScheduler::class.java)
            val previous = jobs.getPendingJob(ID)
            if (due <= 0L) {
                if (previous != null) jobs.cancel(ID)
                return@runCatching false
            }
            // Retain OS backoff on network failures and avoid re-enqueueing
            // on every visibility transition. A legacy periodic job has no due.
            if (previous?.extras?.getLong(DUE) == due) return@runCatching true
            val job = JobInfo.Builder(ID, ComponentName(context, MessageJob::class.java))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setPersisted(true)
                .setMinimumLatency((due - now).coerceIn(0L, INTERVAL))
                .setBackoffCriteria(120000L, JobInfo.BACKOFF_POLICY_EXPONENTIAL)
                .setExtras(PersistableBundle().apply { putLong(DUE, due) })
                .build()
            jobs.schedule(job) == JobScheduler.RESULT_SUCCESS
        }.getOrDefault(false)
    }
}

internal class InboxRead(private val app: Application) {
    private val worker = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())
    @Volatile private var active: PhoneRequest? = null

    fun start(done: (Boolean) -> Unit): Boolean {
        if (MessageJob.visible || inFlight != null) return false
        val inbox = PhoneInbox(app)
        val before = inbox.checkpoint() ?: return false
        val login = cookie() ?: run {
            inbox.finish(before, ReadBatch("", reset = true))
            return false
        }
        val client = PhoneRequest(app)
        val visit = MessageJob.visibilityEpoch
        val pending = inbox.pending()
        active = client
        inFlight = this
        worker.execute {
            val result = runCatching {
                val sid = client.account(login) { RecordAlerts.session(it, before.owner) }
                    ?: return@runCatching ReadBatch("", reset = true)
                RecordAlerts.collect(before.cursor, sid, pending, current = {
                    active === client && !MessageJob.visible && visit == MessageJob.visibilityEpoch && before == inbox.checkpoint() && cookie() == login
                }, compact = { inbox.eligible(it) }) { cursor ->
                    client.records(login, sid, cursor) { it.readBytes() }
                }
            }.getOrElse { failure ->
                if (failure is StatusFailure && failure.status in setOf(401, 403)) ReadBatch("", reset = true)
                else null
            }
            main.post {
                if (active === client) {
                    active = null
                    inFlight = null
                    val current = !MessageJob.visible && visit == MessageJob.visibilityEpoch && before == inbox.checkpoint()
                    val sameLogin = current && cookie() == login
                    // Finish before registering the next job under the same id.
                    // An interrupted read never advances the cursor or deadline.
                    done(!MessageJob.visible && inbox.checkpoint() != null && (!current || sameLogin && result == null))
                    if (current && !sameLogin) inbox.finish(before, ReadBatch("", reset = true))
                    else if (current && result != null) inbox.finish(before, result)
                }
            }
        }
        return true
    }

    private fun cookie() = runCatching {
        PhoneRequest.session(CookieManager.getInstance().getCookie(Portal.SITE + "/"))
    }.getOrNull()

    fun cancel() {
        if (inFlight === this) inFlight = null
        val running = active
        active = null
        if (running != null) Thread { running.stop() }.start()
    }

    fun close() {
        cancel()
        worker.shutdownNow()
    }

    companion object {
        private var inFlight: InboxRead? = null
        val running get() = inFlight != null
    }
}
