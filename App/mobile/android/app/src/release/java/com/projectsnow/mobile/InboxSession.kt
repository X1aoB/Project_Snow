package com.projectsnow.mobile

import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.ConnectivityManager
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.text.format.DateFormat
import java.util.Date

/**
 * A visible, user-started, bounded data fetch session. Only for actual
 * cloud or account retrieval or a separately authorized device letter. No background launch,
 * sticky restart, wake locks, boot start, short-service loops or socket pings.
 * It reuses the readers used by the OS fallback jobs.
 */
class InboxSession : Service() {
    private val handler = Handler(Looper.getMainLooper())
    private val status by lazy { BackgroundStatus(this) }
    private val inbox by lazy { PhoneInbox(this) }
    private val schedule by lazy { LetterSchedule(this) }
    private val reader by lazy { InboxRead(application) }
    private val account by lazy { AccountLetterSchedule(this) }
    private val mailReader by lazy { AccountLetterRead(this) }
    private var mailGeneration: String? = null
    private var letter: LetterRun? = null
    private var until = 0L
    private var closing = false
    private val tick = Runnable { poll() }
    private val expire = Runnable { end() }

    override fun onBind(intent: Intent?) = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val requested = intent?.identifier
        if (intent?.action != ACTION || !status.enabled || !status.allowed || !hasPurpose(this, requested)) {
            stopSelf()
            return START_NOT_STICKY
        }
        if (requested != null) mailGeneration = requested
        if (current !== this) {
            until = SystemClock.elapsedRealtime() + LIMIT
            current = this
            try {
                startForeground(BackgroundStatus.ID, status.notification(), ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
            } catch (_: RuntimeException) {
                end()
                return START_NOT_STICKY
            }
            handler.postDelayed(expire, LIMIT)
        }
        changed()
        return START_NOT_STICKY
    }

    private fun poll() {
        if (current !== this || closing) return
        if (SystemClock.elapsedRealtime() >= until || !status.enabled || !status.allowed || !hasPurpose(this, mailGeneration)) {
            end()
            return
        }
        // The foreground page handles its own sync and letters. On a focus
        // change alone, or transient pause, never run a second writer.
        val now = System.currentTimeMillis()
        val mail = mailGeneration?.let { id -> account.checkpoint(now)?.takeIf { it.generation == id } }
        if (MessageJob.visible) {
            if (mail != null) handler.postDelayed(tick, mail.expires - now)
            return
        }
        val next = schedule.next?.at
        val cloud = inbox.due.takeIf { it > 0 && inbox.checkpoint() != null }
        val check = mail?.let { account.deadline(accelerated = true, now = now) }
        val online = getSystemService(ConnectivityManager::class.java).activeNetwork != null
        if (online && mail != null && check != null && check <= now && !AccountLetterRead.running)
            mailReader.start(mail.generation)
        if (online && next != null && next <= now && !LetterRun.running) {
            val task = LetterRun(application) { changed() }
            if (task.start(next)) letter = task
        }
        if (online && cloud != null && cloud <= now && !InboxRead.running) {
            reader.start { failed ->
                if (failed) inbox.defer()
                changed()
            }
        }
        // Revisit only a known future deadline. OS jobs handle lost network,
        // sleep and process death; no minute polling while offline or idle.
        val at = listOfNotNull(next, cloud, check, mail?.expires).filter { it > now }.minOrNull()
        if (at != null) handler.postDelayed(tick, at - now)
    }

    private fun closeSession() {
        if (closing) return
        closing = true
        if (current === this) current = null
        handler.removeCallbacksAndMessages(null)
        reader.close()
        mailReader.close()
        letter?.stop()
        stopForeground(STOP_FOREGROUND_REMOVE)
        if (status.enabled) {
            inbox.refresh()
            schedule.restore()
            status.refresh()
        }
    }

    private fun end() {
        closeSession()
        stopSelf()
    }

    override fun onTimeout(startId: Int, fgsType: Int) = end()

    override fun onDestroy() {
        closeSession()
        super.onDestroy()
    }

    companion object {
        private const val ACTION = "com.projectsnow.mobile.START_INBOX"
        internal const val LIMIT = 150 * 60000L
        private var current: InboxSession? = null

        internal fun state(context: Context): String {
            val left = (current?.until ?: 0L) - SystemClock.elapsedRealtime()
            if (left <= 0L) return "系统调度"
            return "前台收件至 " + DateFormat.getTimeFormat(context).format(Date(System.currentTimeMillis() + left))
        }

        internal fun accelerating(generation: String?): Boolean = generation != null && current?.let {
            it.mailGeneration == generation && !it.closing && SystemClock.elapsedRealtime() < it.until
        } == true

        private fun hasPurpose(context: Context, generation: String?): Boolean {
            val inbox = PhoneInbox(context)
            val letters = LetterSchedule(context)
            return (inbox.cloud && inbox.synced) ||
                (generation != null && AccountLetterSchedule(context).checkpoint()?.generation == generation) ||
                (letters.enabled && (letters.next != null || LetterRun.running))
        }

        /** Only native confirmation buttons call start, never an alarm. */
        internal fun start(context: Context, includeAccount: Boolean = true): Boolean {
            val status = BackgroundStatus(context)
            if (!MessageJob.visible || !status.enabled || !status.allowed) return false
            val generation = if (includeAccount) AccountLetterSchedule(context).checkpoint()?.generation else null
            if (!hasPurpose(context, generation)) return false
            current?.let {
                // Adding the current account cannot extend an existing session.
                if (generation != null) it.mailGeneration = generation
                status.refresh()
                return true
            }
            return runCatching {
                context.startForegroundService(Intent(context, InboxSession::class.java)
                    .setAction(ACTION).setIdentifier(generation)) != null
            }.getOrDefault(false)
        }

        internal fun changed() {
            current?.let {
                it.handler.removeCallbacks(it.tick)
                it.handler.post(it.tick)
            }
        }

        internal fun stop() { current?.end() }
    }
}
