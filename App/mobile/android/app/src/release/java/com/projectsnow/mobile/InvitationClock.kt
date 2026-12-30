package com.projectsnow.mobile

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.PersistableBundle
import android.webkit.CookieManager
import androidx.core.content.edit

/** A separate, silent, opt-in reminder to check. No network and no fabricated sender. */
internal class InvitationClock(context: Context) {
    private val app = context.applicationContext
    private val prefs = app.getSharedPreferences("device-invitation-v1", Context.MODE_PRIVATE)
    private val notices get() = app.getSystemService(NotificationManager::class.java)
    private val jobs get() = app.getSystemService(JobScheduler::class.java)
    private val inbox get() = PhoneInbox(app)
    val enabled get() = prefs.getBoolean("enabled", false)
    val due get() = prefs.getLong("due", 0)
    private val handled get() = prefs.getLong("handled", 0)
    val pending get() = runCatching { jobs.getPendingJob(ID)?.extras?.getLong(DUE) == due && due > 0 }.getOrDefault(false)

    // No account id, access grant, login cookie, character or private text
    // leaves the app. Scheduler extras contain only an absolute deadline.
    fun scope(): String? = runCatching {
        val owner = inbox.owner.takeIf { Arrival.ownerTag.matches(it) } ?: return null
        val session = PhoneRequest.session(CookieManager.getInstance().getCookie(Portal.SITE + "/")) ?: return null
        digest(owner + "|" + session)
    }.getOrNull()

    private fun allowed() = (Build.VERSION.SDK_INT < 33 ||
        app.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED) &&
        notices.areNotificationsEnabled() && notices.getNotificationChannel(CHANNEL)?.importance != NotificationManager.IMPORTANCE_NONE

    fun clear() {
        cancel()
        prefs.edit { clear() }
    }

    /** A website rollback or access rejection invalidates a time, not the
     * user's preference for this account. A new site must confirm a new plan. */
    fun withdraw() {
        cancel()
        prefs.edit { remove("due") }
    }

    private fun cancel() {
        BackgroundReceiver.alarm(app, ALARM, ID, 0)
        runCatching { if (jobs.getPendingJob(ID) != null) jobs.cancel(ID) }
        notices.cancel(ID)
    }

    fun current(): Boolean {
        if (!enabled) return false
        if (scope()?.let { it == prefs.getString("scope", "") } != true) {
            clear()
            return false
        }
        return true
    }

    fun enable(expected: String, at: Long, now: Long = System.currentTimeMillis()): Boolean {
        if (scope() != expected || !future(at, now)) return false
        notices.createNotificationChannel(NotificationChannel(CHANNEL, "来信到时提醒", NotificationManager.IMPORTANCE_LOW).apply {
            description = "提醒打开终端看看，不代表收到新消息"
            lockscreenVisibility = Notification.VISIBILITY_PRIVATE
        })
        if (!allowed()) return false
        prefs.edit {
            putBoolean("enabled", true)
            putString("scope", expected)
            putInt("build", BuildConfig.VERSION_CODE)
        }
        return plan(at, now)
    }

    fun plan(at: Long, now: Long = System.currentTimeMillis()): Boolean {
        if (!current()) return false
        if (at == 0L) {
            withdraw()
            return true
        }
        if (!future(at, now)) {
            withdraw()
            return false
        }
        if (at == handled) return false
        if (at != due) {
            cancel()
            prefs.edit { putLong("due", at) }
        }
        if (!allowed()) { cancel(); return false }
        if (pending) return true
        BackgroundReceiver.alarm(app, ALARM, ID, at)
        return runCatching {
            val job = JobInfo.Builder(ID, ComponentName(app, InvitationJob::class.java))
                .setMinimumLatency(at - now)
                .setPersisted(true)
                .setExtras(PersistableBundle().apply { putLong(DUE, at) })
                .build()
            jobs.schedule(job) == JobScheduler.RESULT_SUCCESS
        }.getOrDefault(false)
    }

    fun restore(now: Long = System.currentTimeMillis()) {
        if (!current() || due <= 0L) return
        if (due <= now) fire(due, MessageJob.visible, now)
        else {
            if (allowed()) BackgroundReceiver.alarm(app, ALARM, ID, due)
            plan(due, now)
        }
    }

    fun foreground(now: Long = System.currentTimeMillis()) {
        notices.cancel(ID)
        if (!current() || due <= 0) return
        if (future(due, now)) plan(due, now) else consume()
    }

    private fun consume() {
        val at = due
        cancel()
        if (at > 0) prefs.edit { putLong("handled", at).remove("due") }
    }

    fun received() {
        if (enabled) consume()
    }

    fun fire(at: Long, foreground: Boolean, now: Long = System.currentTimeMillis()): Boolean {
        if (!current() || at != due || at <= 0 || at == handled) return false
        if (at > now) {
            cancel()
            plan(at, now)
            return false
        }
        consume()
        if (foreground || now - at > 15 * 60000L || !allowed() || inbox.quiet().includes(at) ||
            inbox.quiet().includes(now)) return false
        val launch = Intent(app, MainActivity::class.java).setAction(Intent.ACTION_MAIN)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        val tap = PendingIntent.getActivity(app, ID, launch, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        fun builder() = Notification.Builder(app, CHANNEL).setSmallIcon(R.drawable.ic_notice)
            .setCategory(Notification.CATEGORY_REMINDER).setContentIntent(tap).setAutoCancel(true)
            .setTimeoutAfter(15 * 60000L).setOnlyAlertOnce(true)
        val redacted = builder().setContentTitle("小吉终端").setContentText("定时提醒").build()
        val notice = builder().setContentTitle("来信检查时间到了").setContentText("打开小吉终端看看，可能还没有新消息。")
            .setVisibility(Notification.VISIBILITY_PRIVATE).setPublicVersion(redacted).build()
        return runCatching { notices.notify(ID, notice); true }.getOrDefault(false)
    }

    companion object {
        const val ID = 64122
        const val ALARM = "com.projectsnow.mobile.CHECK_REMINDER"
        const val DUE = "at"
        const val CHANNEL = "snow.invitation"
        fun future(at: Long, now: Long) = at > now && at <= now + 130 * 60000L
    }
}

class InvitationJob : JobService() {
    override fun onStartJob(params: JobParameters): Boolean {
        BackgroundStatus(this).honorUserStop()
        InvitationClock(this).fire(params.extras.getLong(InvitationClock.DUE), MessageJob.visible)
        return false
    }
    override fun onStopJob(params: JobParameters) = false
}
