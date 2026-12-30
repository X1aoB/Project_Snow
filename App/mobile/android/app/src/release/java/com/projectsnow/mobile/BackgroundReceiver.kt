package com.projectsnow.mobile

import android.app.AlarmManager
import android.app.ActivityManager
import android.app.ApplicationExitInfo
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build
import androidx.core.content.edit
import java.util.UUID

/**
 * User-controlled status, not an always-running process. Android owns all
 * delivery (jobs and inexact alarms) even when there is no activity.
 * PendingIntents never carry an account, plan, text, cookie or chat address.
 */
internal class BackgroundStatus(context: Context) {
    private val app = context.applicationContext
    private val prefs = app.getSharedPreferences("background-status-v1", Context.MODE_PRIVATE)
    private val manager get() = app.getSystemService(NotificationManager::class.java)
    private val token get() = prefs.getString("instance", null)
    val enabled get() = token != null
    val pausedReason get() = prefs.getString("paused", null)
    val allowed get() = PhoneInbox(app).allowed() &&
        manager.getNotificationChannel(CHANNEL)?.importance != NotificationManager.IMPORTANCE_NONE
    private fun blocked() = app.getSystemService(android.app.ActivityManager::class.java).isBackgroundRestricted

    fun enable(): Boolean {
        val inbox = PhoneInbox(app)
        if (!inbox.enabled || !inbox.configured || !Arrival.ownerTag.matches(inbox.owner)) return false
        manager.createNotificationChannel(NotificationChannel(CHANNEL, "后台运行状态", NotificationManager.IMPORTANCE_LOW).apply {
            description = "显示后台检查状态，随时可以停止"
            lockscreenVisibility = Notification.VISIBILITY_PRIVATE
            setShowBadge(false)
            setSound(null, null)
        })
        if (!allowed) return false
        if (!enabled) {
            grantedInProcess = true
            prefs.edit {
                putString("instance", UUID.randomUUID().toString())
                putLong("started", System.currentTimeMillis())
                putInt("version", BuildConfig.VERSION_CODE)
                remove("paused")
            }
        }
        return refresh().also {
            if (!it) clear()
            else AccountLetterSchedule(app).refresh()
        }
    }

    fun clear() {
        grantedInProcess = false
        prefs.edit { clear() }
        InboxSession.stop()
        manager.cancel(ID)
    }

    // Task Manager's Stop sends no callback. Before a persisted job can
    // act in a new process, honor an explicit OS-level user termination.
    fun honorUserStop(replaced: Boolean = false) {
        val letters = LetterSchedule(app)
        val checkLetters = letters.independent && !letters.confirmedHere
        val checkStatus = enabled && !grantedInProcess
        if (!checkStatus && !checkLetters) return
        if (Build.VERSION.SDK_INT < 30) {
            // Android 10 has no application exit history. A new process
            // cannot tell a manual restart after force-stop from eviction.
            // The non-billable, read-only inbox has a separate opt-in.
            letters.requireCurrentProcessConsent()
            return
        }
        val manager = app.getSystemService(ActivityManager::class.java)
        val main = app.applicationInfo.processName ?: app.packageName
        // Stop tears down WebView renderers as well. Their later EXIT_SELF
        // is not the disposition of the application process. Both APIs
        // keep a bounded history, in descending order; zero asks for all.
        // Never cache a negative result: startup records can be incomplete
        // until after the first frame, and BOOT_COMPLETED can run earlier.
        val since = if (checkLetters) letters.paidAt else prefs.getLong("started", 0L)
        val history = runCatching {
            manager.getHistoricalProcessExitReasons(app.packageName, 0, 0)
                .filter { it.processName == main && it.timestamp >= since }
        }.getOrNull()
        val requested = history?.any { it.reason == ApplicationExitInfo.REASON_USER_REQUESTED } == true
        var forced = false
        var unidentifiedStop = false
        if (Build.VERSION.SDK_INT >= 35) runCatching {
            val starts = manager.getHistoricalProcessStartReasons(0).filter { it.processName == main }
            val pid = android.os.Process.myPid()
            val current = starts.filter { it.pid > 0 && it.pid == pid }
            forced = current.any { it.wasForceStopped() }
            // A redacted PID does not identify this process. Treat a stop
            // on the most recent unidentified launch as ambiguous, never
            // as permission to resume a potentially billable operation.
            val newest = starts.firstOrNull()
            unidentifiedStop = current.isEmpty() && newest?.pid == 0 && newest.wasForceStopped()
        }
        val reason = pauseReason(forced, requested || unidentifiedStop,
            replaced && prefs.getInt("version", 0) != BuildConfig.VERSION_CODE && Build.VERSION.SDK_INT < 34)
            ?: if (history.isNullOrEmpty()) "无法确认上次停止原因，请重新开启后台提醒" else null
        if (reason != null) {
            stop()
            if (checkLetters) letters.disable()
            prefs.edit { putString("paused", reason) }
        } else prefs.edit { putInt("version", BuildConfig.VERSION_CODE) }
    }

    fun stop(instance: String? = token) {
        if (instance == null || instance != token) return
        clear()
        val letters = LetterSchedule(app)
        if (!letters.independent) letters.disable()
        InvitationClock(app).clear()
        PhoneInbox(app).stopChecks()
    }

    fun description(): String {
        val inbox = PhoneInbox(app)
        val letter = LetterSchedule(app)
        val account = AccountLetterSchedule(app)
        val cloud = when {
            !inbox.cloud -> "云记录未开启或已暂停"
            !inbox.synced -> "云消息检查未开启"
            inbox.waitingForCursor -> "等待同步游标"
            !inbox.scheduled -> "云检查未排期"
            else -> "云消息定期检查"
        }
        val active = when {
            account.enabled -> account.description()
            !letter.lastState.isNullOrEmpty() -> letter.lastState
            !letter.enabled -> "后台主动来信未开启"
            letter.pending -> "主动来信已安排"
            else -> "等待有效来信计划"
        }
        return listOfNotNull(InboxSession.state(app), if (blocked()) "系统限制后台运行" else null, cloud, active)
            .joinToString(" · ")
    }

    fun refresh(): Boolean {
        val instance = token ?: return false
        InboxSession.changed()
        val inbox = PhoneInbox(app)
        if (!inbox.enabled || !allowed) {
            manager.cancel(ID)
            return false
        }
        return runCatching { manager.notify(ID, notification(instance)) }.isSuccess
    }

    fun notification(instance: String = checkNotNull(token)): Notification {
        val stop = Intent(app, BackgroundReceiver::class.java).setAction(STOP).setIdentifier(instance)
        val action = PendingIntent.getBroadcast(app, ID, stop, PendingIntent.FLAG_IMMUTABLE)
        val open = PendingIntent.getActivity(app, ID,
            Intent(app, MainActivity::class.java).setAction(Intent.ACTION_MAIN)
                .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP), PendingIntent.FLAG_IMMUTABLE)
        fun builder() = Notification.Builder(app, CHANNEL).setSmallIcon(R.drawable.ic_notice)
            .setCategory(Notification.CATEGORY_STATUS).setOngoing(true).setOnlyAlertOnce(true)
            .setShowWhen(false).setContentIntent(open).setContentTitle("小吉终端 · 后台提醒")
        val text = description()
        return builder().setContentText(text).setStyle(Notification.BigTextStyle().bigText(text))
            .setVisibility(Notification.VISIBILITY_PRIVATE).setPublicVersion(builder().build())
            .addAction(Notification.Action.Builder(null, "停止后台提醒", action).apply {
                if (Build.VERSION.SDK_INT >= 31) setAuthenticationRequired(true)
            }.build())
            .build()
    }

    companion object {
        // A fresh user confirmation supersedes a previous stop. Only an
        // explicit enable, never an optimistic startup probe, sets this.
        private var grantedInProcess = false
        // On older Android, removal from recents and package replacement
        // can share a reason with Stop. Never assume permission to restart.
        internal fun pauseReason(forced: Boolean, requested: Boolean, legacyUpdate: Boolean) = when {
            forced -> "应用曾被强行停止，请重新确认是否开启"
            requested && legacyUpdate -> "系统更新后未能确认是否手动停止，请重新开启"
            requested -> "系统报告上次任务被移除或停止，请重新开启"
            else -> null
        }
        const val CHANNEL = "snow.background"
        const val ID = 64124
        const val STOP = "com.projectsnow.mobile.STOP_CHECKS"
    }
}

/** With Android 15+ a force-stop cancels intents. We never try to bypass
 * the stopped state. The system sends BOOT_COMPLETED after user unlock. */
class BackgroundReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val app = context.applicationContext
        BackgroundStatus(app).honorUserStop(intent.action == Intent.ACTION_MY_PACKAGE_REPLACED)
        when (intent.action) {
            BackgroundStatus.STOP -> BackgroundStatus(app).stop(intent.identifier)
            InvitationClock.ALARM -> InvitationClock(app).fire(intent.getLongExtra(InvitationClock.DUE, 0), MessageJob.visible)
            LetterSchedule.ALARM -> LetterSchedule(app).wake(intent.getLongExtra(InvitationClock.DUE, 0))
            Intent.ACTION_BOOT_COMPLETED, Intent.ACTION_MY_PACKAGE_REPLACED,
            Intent.ACTION_TIME_CHANGED, Intent.ACTION_TIMEZONE_CHANGED -> {
                val inbox = PhoneInbox(app)
                if (!inbox.configured) return
                inbox.refresh()
                InvitationClock(app).restore()
                LetterSchedule(app).restore()
                BackgroundStatus(app).refresh()
            }
        }
    }

    companion object {
        // Use only for user-scheduled events, never recurring cloud polling.
        fun alarm(context: Context, action: String, id: Int, at: Long) {
            runCatching {
                val alarms = context.getSystemService(AlarmManager::class.java)
                val intent = Intent(context, BackgroundReceiver::class.java).setAction(action)
                    .putExtra(InvitationClock.DUE, at)
                val flags = if (at > 0) PendingIntent.FLAG_UPDATE_CURRENT else PendingIntent.FLAG_NO_CREATE
                val token = PendingIntent.getBroadcast(context, id, intent,
                    PendingIntent.FLAG_IMMUTABLE or flags) ?: return
                if (at > 0) alarms.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, token)
                else { alarms.cancel(token); token.cancel() }
            }
        }
    }
}
