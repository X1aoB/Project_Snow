package com.projectsnow.mobile

import android.app.Application
import android.app.job.JobParameters
import android.app.job.JobService
import android.net.ConnectivityManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.webkit.WebView

/** Both schedulers use the same reservation and the same single writer. */
class LetterJob : JobService() {
    private var task: LetterRun? = null
    private var deadline = 0L

    override fun onStartJob(params: JobParameters): Boolean {
        BackgroundStatus(this).honorUserStop()
        val due = params.extras.getLong(InvitationClock.DUE)
        val run = LetterRun(application) {
            task = null
            deadline = 0L
            jobFinished(params, false)
        }
        // A competing alarm, foreground service or duplicate scheduler
        // callback must not replace the owner of the accepted stop callback.
        if (!run.start(due)) return false
        task = run
        deadline = due
        return true
    }

    override fun onStopJob(params: JobParameters): Boolean {
        var waitForNetwork = false
        if (params.extras.getLong(InvitationClock.DUE) == deadline) {
            val disconnected = if (Build.VERSION.SDK_INT >= 31)
                params.stopReason == JobParameters.STOP_REASON_CONSTRAINT_CONNECTIVITY
            else getSystemService(ConnectivityManager::class.java).activeNetwork == null
            waitForNetwork = disconnected && task?.deferForNetwork() == true
            if (!waitForNetwork) task?.stop()
            task = null
            deadline = 0L
        }
        return waitForNetwork
    }

    override fun onDestroy() {
        task?.stop()
        super.onDestroy()
    }
}

internal class LetterRun(private val app: Application, private val done: () -> Unit) {
    private val handler = Handler(Looper.getMainLooper())
    private val schedule = LetterSchedule(app)
    private lateinit var plan: LetterPlan
    private var page: LetterPage? = null
    private var lease: LetterHandoff? = null
    private var following: LetterPlan? = null
    private var submitted = false
    private var posted = false
    private val timeout = Runnable { finish(if (submitted) "unknown" else "unavailable") }

    fun start(at: Long): Boolean {
        if (running) return false
        val expected = schedule.next ?: return false
        val now = System.currentTimeMillis()
        // A transient focus loss or pause may still be fully visible. Do
        // not spend or consume here. onStop can rearm this same deadline.
        if (MessageJob.visible) return false
        if (expected.at != at || expected.at > now) {
            handler.post { schedule.restore(force = true) }
            return false
        }
        if (!schedule.eligible(expected, now)) {
            val state = when {
                !expected.due(now) -> "expired"
                !schedule.validScope() -> "unavailable"
                else -> "skipped"
            }
            schedule.complete(expected, state)
            BackgroundStatus(app).refresh()
            return false
        }
        plan = expected
        active = this
        // Always return from onStartJob before finishing a synchronous JS
        // failure, and before loading a WebView implementation.
        handler.post {
            if (active !== this) return@post
            handler.postDelayed(timeout, START_TIMEOUT)
            runCatching {
                val live = LetterPage.live
                if (live != null) {
                    page = live
                    dispatch(live)
                } else openWorker()
            }.onFailure { finish("unavailable") }
        }
        return true
    }

    private fun openWorker() {
        val cold = LetterPage(WebView(app), cold = true)
        page = cold
        cold.load()
    }

    private fun dispatch(target: LetterPage) {
        if (active !== this || page !== target || submitted || !target.ready) return
        if (!target.cold && target.handoff.requested) {
            if (target.handoff.waiting) return // bounded by the same startup timeout
            if (MessageJob.visible || !target.trusted() || !schedule.validScope() ||
                !target.handoff.permits(schedule.scope,plan) || schedule.next != plan) {
                finish("unavailable")
                return
            }
            lease = target.handoff
            runCatching { openWorker() }.onFailure { finish("unavailable") }
            return
        }
        if (lease?.permits(schedule.scope,plan) == false) {
            finish("unavailable")
            return
        }
        if (!target.trusted() || target.session != schedule.scope ||
            (target.cold || schedule.local) && (target.offered != plan || !schedule.matches(target.access)) ||
            !schedule.begin(plan, System.currentTimeMillis())) {
            finish("unavailable")
            return
        }
        submitted = true
        BackgroundStatus(app).refresh()
        handler.removeCallbacks(timeout)
        handler.postDelayed(timeout, EXECUTION_TIMEOUT)
        target.begin(plan, System.currentTimeMillis() + EXECUTION_TIMEOUT) { accepted ->
            if (active === this && !accepted) finish("unavailable")
        }
    }

    private fun finish(state: String, stopped: Boolean = false) {
        if (active !== this) return
        active = null
        handler.removeCallbacks(timeout)
        page?.close(plan)
        page = null
        schedule.complete(plan, state)
        lease?.advance(schedule.scope,plan,following?.takeIf { it == schedule.next },state)
        if (!stopped) done()
        // A replacement plan received during a request belongs to the next
        // job. It cannot be cleared by the preceding job's late callback.
        if (schedule.enabled) schedule.restore(force = true)
        BackgroundStatus(app).refresh()
    }

    fun stop() {
        if (active === this) finish(if (submitted) "unknown" else "unavailable", stopped = true)
    }

    // The OS can withdraw the required network while a cold page is
    // starting. Preserve that exact deadline only before reservation. Once
    // the page can accept a request, ordinary reconciliation must win.
    fun deferForNetwork(): Boolean {
        if (active !== this || submitted || !schedule.local || MessageJob.visible ||
            !schedule.validScope() || schedule.next != plan || schedule.reserved(plan.id)) return false
        active = null
        handler.removeCallbacks(timeout)
        page?.close(plan)
        page = null
        BackgroundStatus(app).refresh()
        return true
    }

    companion object {
        private const val START_TIMEOUT = 45000L
        private const val EXECUTION_TIMEOUT = 240000L
        private var active: LetterRun? = null
        internal val running get() = active != null
        internal fun uses(target: LetterPage) = active?.page === target
        internal fun documentReady(target: LetterPage) = active?.dispatch(target)
        internal fun cancel() {
            active?.let { it.finish(if (it.submitted) "unknown" else "unavailable") }
        }
        internal fun unavailable(target: LetterPage) {
            if (uses(target)) cancel()
        }
        internal fun canDeliver(target: LetterPage, expected: String? = null): Boolean {
            val job = active ?: return false
            return job.page === target && job.submitted && !MessageJob.visible &&
                (expected == null || expected == job.plan.id) &&
                target.session == job.schedule.scope && job.schedule.validScope()
        }
        internal fun arrived(target: LetterPage, success: Boolean) {
            if (uses(target) && success) active?.posted = true
        }
        internal fun successor(target: LetterPage, next: LetterPlan) {
            val job = active ?: return
            if (!target.cold || target !== job.page || !job.submitted || target.session != job.schedule.scope) return
            job.following = next.takeIf { it != job.plan && it == job.schedule.next && !it.cancelled }
        }
        internal fun result(target: LetterPage, plan: LetterPlan, state: String): Boolean {
            val job = active ?: return false
            if (job.page !== target || !job.submitted || job.plan != plan ||
                state !in setOf("delivered", "skipped", "busy", "expired", "unavailable", "unknown")) return false
            // A site receipt cannot create a notification. Only a real
            // message event can do that. Keep uncertain handoffs explicit.
            job.finish(if (state == "delivered" && !job.posted) "unknown" else state)
            return true
        }
    }
}
