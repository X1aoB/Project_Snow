package com.projectsnow.mobile

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.BitmapFactory
import android.os.Build
import androidx.core.content.edit
import org.json.JSONArray
import org.json.JSONObject
import java.util.UUID

internal data class CloudCheckpoint(val owner: String, val cursor: String, val since: Long)
internal data class Room(val kind: String, val room: String, val owner: String, val remote: Boolean, val eventId: String? = null)

/** Called on the main thread, including when a background job delivers a batch.
 * This is NOT a chat store. Keys are opaque receipts and bounded deduplication hashes.
 */
internal class PhoneInbox(
    context: Context,
    private val notify: (NotificationManager, String, Int, Notification) -> Unit = NotificationManager::notify
) {
    private val app = context.applicationContext
    private val prefs = app.getSharedPreferences("device-inbox-v1", Context.MODE_PRIVATE)
    private val notices get() = app.getSystemService(NotificationManager::class.java)
    val enabled get() = prefs.getBoolean("enabled", false)
    val synced get() = enabled && prefs.getBoolean("synced", false)
    val configured get() = prefs.contains("owner")
    val owner get() = prefs.getString("owner", "").orEmpty()
    val cloud get() = configured && owner.isNotEmpty() && prefs.getBoolean("cloud", false)
    private val since get() = prefs.getLong("since", 0L)
    private val cursor get() = prefs.getString("cursor", "").orEmpty()
    internal val due get() = prefs.getLong("due", 0L)
    internal val checkedAt get() = prefs.getLong("checked", 0L)
    internal val waitingForCursor get() = cloud && synced && allowed() && !Arrival.watermark(cursor)
    internal val scheduled get() = prefs.getBoolean("scheduled", false)
    private val muted get() = prefs.getStringSet("muted", setOf()).orEmpty()
    private val actors get() = JSONObject(prefs.getString("actors", "{}")!!)
    private val routes get() = JSONObject(prefs.getString("routes", "{}")!!)

    fun allowed() = (Build.VERSION.SDK_INT < 33 ||
        app.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED) &&
        notices.areNotificationsEnabled() && notices.getNotificationChannel(CHANNEL)?.importance != NotificationManager.IMPORTANCE_NONE

    fun clear() {
        AccountLetterSchedule(app).clear()
        BackgroundStatus(app).clear()
        LetterSchedule(app).clear()
        InvitationClock(app).clear()
        dismiss()
        prefs.edit { clear() }
        MessageJob.schedule(app, 0L)
    }

    fun stopChecks() {
        prefs.edit { putBoolean("synced", false).remove("cursor").remove("due").remove("checked").remove("pending") }
        refresh()
    }

    private fun dismiss() {
        val current = routes
        for (key in current.keys()) notices.cancel(key, NOTICE)
        prefs.edit { remove("routes") }
    }

    fun dismissLetters() {
        val records = routes
        val removed = records.keys().asSequence().filter { records.getJSONObject(it).has("mail") }.toList()
        if (removed.isEmpty()) return
        for (key in removed) {
            records.remove(key)
            notices.cancel(key, NOTICE)
        }
        prefs.edit(commit = true) { putString("routes", records.toString()) }
    }

    // The WebView can finish reading before Android's first account poll.
    // A pending hash is inert until a permitted poll independently verifies
    // this login, server session and exact inbox message. Never hide a room.
    private val letterReads get() = prefs.getString("letterReads", "").orEmpty().split(' ').filter(String::isNotEmpty)

    private fun letterRead(scope: String, sessionId: String, room: String, id: String) =
        digest("$scope|$sessionId|thread:$room|$id")

    fun acknowledgeLetter(args: JSONObject, binding: String?): Boolean {
        if (!enabled || !MessageJob.visible || binding == null || binding != InvitationClock(app).scope() ||
            args.length() != 5 || args.opt("v") != 1 || args.opt("owner") != owner) return false
        val session = Policy.ticket(args.opt("sessionId") as? String)
        val room = args.opt("room") as? String ?: return false
        val id = args.opt("messageId") as? String ?: return false
        if (session.isEmpty() || !Arrival.address.matches(room) || !id.startsWith("proactive:") ||
            Policy.ticket(id.removePrefix("proactive:")).isEmpty()) return false
        val hash = letterRead(binding, session, room, id)
        val previous = letterReads
        if (hash !in previous) prefs.edit { putString("letterReads", (previous + hash).takeLast(256).joinToString(" ")) }
        return true
    }

    fun acknowledgedLetters(binding: String, verifiedSession: String?): (Arrival) -> Boolean {
        if (verifiedSession == null) return { false }
        val receipts = letterReads.toSet()
        return { it.kind == "thread" && letterRead(binding, verifiedSession, it.room, it.id) in receipts }
    }

    /** Only the active app document can acknowledge a read. Keep the delivery
     * receipts so a later cloud sync cannot repost an already read card. */
    fun read(kind: String, room: String): Boolean {
        if (!configured) return false
        val all = kind == "all" && room.isEmpty()
        if (!all && (kind !in setOf("thread", "group") || !Arrival.address.matches(room))) return false
        if (all) dismiss() else {
            val key = digest("$kind:$room")
            val records = routes
            if (records.remove(key) != null) {
                notices.cancel(key, NOTICE)
                prefs.edit { putString("routes", records.toString()) }
            }
        }
        val pending = pending().filter { all || it.kind == kind && it.room == room }
        if (pending.isNotEmpty()) {
            val history = prefs.getString("seen", "").orEmpty().split(' ').filter(String::isNotEmpty)
            val seen = (history + pending.map { it.fingerprint }).distinct().takeLast(256)
            prefs.edit { putString("seen", seen.joinToString(" ")) }
        }
        return true
    }

    fun enable(on: Boolean, sync: Boolean = false, now: Long = System.currentTimeMillis()): Boolean {
        if (on) {
            notices.createNotificationChannel(NotificationChannel(CHANNEL, "角色消息", NotificationManager.IMPORTANCE_HIGH).apply {
                description = "单聊和群聊中收到的新消息"
                lockscreenVisibility = Notification.VISIBILITY_PRIVATE
            })
            if (!allowed()) return false
        }
        val reset = !on || !enabled
        if (!on) {
            BackgroundStatus(app).clear()
            val letters = LetterSchedule(app)
            if (!letters.independent) letters.disable()
        }
        if (reset) dismiss()
        val background = on && sync && cloud
        prefs.edit {
            if (reset) putLong("since", now).remove("seen").remove("letterReads")
            if (reset || !background) remove("cursor").remove("due").remove("checked").remove("pending")
            putBoolean("enabled", on)
            putBoolean("synced", background)
        }
        refresh()
        return true
    }

    fun scope(args: JSONObject): Boolean {
        val next = args.optString("owner")
        if (next.isNotEmpty() && !Arrival.ownerTag.matches(next)) return false
        val list = args.optJSONArray("actors") ?: return false
        val characters = JSONObject()
        for (index in 0 until minOf(128, list.length())) {
            val row = list.optJSONArray(index) ?: continue
            val id = row.optString(0)
            val name = Arrival.name(row.optString(1))
            if (Arrival.address.matches(id) && name.isNotBlank()) characters.put(id, name)
        }
        val skip = args.optJSONArray("muted") ?: JSONArray()
        val silence = (0 until minOf(skip.length(), 1024)).map { skip.optString(it) }.filter { Arrival.address.matches(it) }.toSet()
        val hours = args.optJSONObject("quiet") ?: JSONObject()
        val active = next.isNotEmpty() && args.optBoolean("enabled")
        if (configured && owner != next) clear()
        prefs.edit {
            putString("owner", next)
            putBoolean("cloud", active)
            putStringSet("muted", silence)
            putString("actors", characters.toString())
            putBoolean("quiet", hours.optBoolean("enabled", true))
            putString("start", hours.optString("start", "00:00").take(5))
            putString("end", hours.optString("end", "08:00").take(5))
            putString("zone", hours.optString("timeZone", "local").take(80))
            if (!active) remove("cursor").remove("due").remove("checked").remove("pending")
        }
        refresh()
        return true
    }

    fun acceptCursor(account: String, value: String): Boolean {
        if (!cloud || !synced || account != owner || !Arrival.newer(value, cursor)) return false
        prefs.edit { putString("cursor", value).remove("pending") }
        refresh()
        return true
    }

    fun checkpoint(): CloudCheckpoint? = if (cloud && synced && Arrival.watermark(cursor) && allowed())
        CloudCheckpoint(owner, cursor, since) else null

    /** Absolute wall time survives app stops and boot. Recreating a Job only
     * requests the *remaining* interval. Resume, scope and foreground cursor
     * changes never postpone an already scheduled check. */
    fun refresh(now: Long = System.currentTimeMillis()) {
        AccountLetterSchedule(app).refresh(now)
        val next = when {
            checkpoint() == null -> 0L
            due <= 0 -> now + MessageJob.INTERVAL
            due > now + MessageJob.INTERVAL -> now // clock moved backwards
            else -> due
        }
        if (next > 0 && next != due) prefs.edit { putLong("due", next) }
        val ok = MessageJob.schedule(app, next, now)
        if (scheduled != ok) prefs.edit { putBoolean("scheduled", ok) }
        BackgroundStatus(app).refresh()
    }

    fun defer(now: Long = System.currentTimeMillis()) {
        if (checkpoint() != null) {
            prefs.edit { putLong("due", now + 120000L) }
            refresh(now)
        }
    }

    fun pending(): List<Arrival> {
        val rows = JSONArray(prefs.getString("pending", "[]"))
        return (0 until rows.length()).mapNotNull { index ->
            val row = rows.getJSONArray(index)
            // Pre-filter versions stored only opaque fingerprints. A legacy
            // thread candidate might be an account letter. Keep the cursor
            // and group receipts but never alert from an ambiguous copy.
            if (row.getString(0) == "thread" && !row.optBoolean(6)) return@mapNotNull null
            Arrival(row.getString(0),row.getString(1),row.getString(2),"receipt",row.getLong(3),
                savedFingerprint = row.getString(4), bubbles = Arrival.bubbles(row.opt(5)))
        }
    }

    fun eligible(messages: List<Arrival>, now: Long = System.currentTimeMillis()): List<Arrival> {
        // Apply eligibility before choosing the newest per room or the burst
        // limit. A muted, stale, duplicate or unknown sender cannot crowd out
        // an eligible arrival (including an earlier one in the same group).
        val known = actors
        val skip = muted
        val seen = prefs.getString("seen", "").orEmpty().split(' ').toSet()
        val hours = quiet()
        return messages.filter {
            it.valid(since, now) && it.room !in skip && known.optString(it.sender).isNotEmpty() &&
                !hours.includes(it.at) && !hours.includes(now) && it.fingerprint !in seen
        }.distinctBy(Arrival::fingerprint)
            .groupBy { it.destination }.values.flatMap { it.sortedByDescending(Arrival::at).take(3) }
            .sortedByDescending(Arrival::at).take(96)
    }

    fun finish(snapshot: CloudCheckpoint, result: ReadBatch, now: Long = System.currentTimeMillis()) {
        // A new session, a foreground sync and a sign-out all supersede a pending job.
        if (snapshot != checkpoint()) return
        if (result.reset) {
            prefs.edit { remove("cursor").remove("due").remove("checked").remove("pending") }
            refresh(now)
            return
        }
        val candidates = eligible(result.messages, now)
        if (result.more) {
            if (!Arrival.newer(result.cursor, cursor)) return
            val rows = JSONArray()
            for (item in candidates) rows.put(JSONArray().put(item.kind).put(item.room).put(item.sender)
                .put(item.at).put(item.fingerprint).put(Arrival.bubbles(item.bubbles)).put(true))
            // Commit the cursor and its undelivered receipts together. No chat
            // text or raw message ids are persisted. Never alert mid-backlog.
            prefs.edit {
                putString("pending", rows.toString()).putString("cursor", result.cursor)
                putLong("due", now + if (result.retry) 120000L else 30000L)
            }
            refresh(now)
            return
        }
        // One system entry per room. Only new, eligible messages can add
        // bubbles to an existing card.
        val rooms = candidates.distinctBy(Arrival::fingerprint).groupBy(Arrival::destination)
        for (items in rooms.values.sortedBy { it.first().at }.takeLast(5)) {
            if (!post(items, snapshot.owner, reading = false, remote = true, now = now)) {
                // A failed system handoff must not advance the cloud cursor.
                // Already posted rooms are filtered by their own receipts.
                prefs.edit { putLong("due", now + 120000L) }
                refresh(now)
                return
            }
        }
        prefs.edit {
            if (Arrival.newer(result.cursor, cursor)) putString("cursor", result.cursor)
            remove("pending")
            putLong("checked", now).putLong("due", now + MessageJob.INTERVAL)
        }
        refresh(now)
    }

    internal fun quiet() = QuietTime(prefs.getBoolean("quiet", true), prefs.getString("start", "")!!,
        prefs.getString("end", "")!!, prefs.getString("zone", "local")!!)

    fun deliver(
        arrival: Arrival, account: String, reading: Boolean = false, remote: Boolean = false,
        now: Long = System.currentTimeMillis()
    ) = post(listOf(arrival), account, reading, remote, now)

    /** Only the authenticated inbox parser supplies an event. Do not infer
     * one from a cloud record, a message id, or another card in the room. */
    fun deliverLetter(item: LetterReceipt, snapshot: MailScope, now: Long): Boolean {
        if (item.arrival.kind != "thread" || Policy.ticket(item.eventId).isEmpty() ||
            snapshot != AccountLetterSchedule(app).checkpoint(now)) return false
        val mail = JSONObject().put("eventId", item.eventId).put("session", snapshot.session)
            .put("expires", snapshot.expires)
        return post(listOf(item.arrival), snapshot.owner, reading = false, remote = true, now = now, mail = mail)
    }

    private fun post(
        items: List<Arrival>, account: String, reading: Boolean, remote: Boolean, now: Long, mail: JSONObject? = null
    ): Boolean {
        val arrival = items.first()
        if (!configured || account != owner || !arrival.valid(since, now)) return false
        val name = actors.optString(arrival.sender)
        if (name.isEmpty()) return false
        if (reading) read(arrival.kind, arrival.room)
        val history = prefs.getString("seen", "").orEmpty().split(' ').filter(String::isNotEmpty)
        val fingerprint = arrival.fingerprint
        if (fingerprint in history) return false
        if (arrival.kind == "thread" && now - arrival.at <= 15 * 60000L) InvitationClock(app).received()
        if (!enabled) return false
        val seen = (history + items.map { it.fingerprint }).takeLast(256).joinToString(" ")
        if (!allowed()) return false
        val silence = quiet()
        if (reading || arrival.room in muted || silence.includes(arrival.at) || silence.includes(now)) {
            prefs.edit { putString("seen", seen) }
            return false
        }
        val key = digest(arrival.destination)
        val ticket = UUID.randomUUID().toString()
        // The system tray, not a persisted counter, tells us whether the
        // previous card survived a swipe, timeout, click or process restart.
        val records = routes
        val route = records.optJSONObject(key)
        val previous = if (route == null || now - route.optLong("time") !in 0..86400000L) 0 else
            runCatching { notices.activeNotifications.firstOrNull {
                it.id == NOTICE && it.tag == key && it.notification.channelId == CHANNEL
            }?.notification?.number }.getOrNull()?.coerceAtLeast(0) ?: 0
        val count = (previous.toLong() + items.sumOf { Arrival.bubbles(it.bubbles) })
            .coerceAtMost(Int.MAX_VALUE.toLong()).toInt()
        val posted = runCatching { notify(notices, key, NOTICE, notification(ticket, name, arrival, count)) }
        if (posted.isFailure) return false
        records.put(key, JSONObject().put("ticket", ticket).put("kind", arrival.kind).put("room", arrival.room)
            .put("remote", remote || previous > 0 && route?.optBoolean("remote") == true).put("time", now)
            .put("mail", mail))
        val all = records.keys().asSequence().toList().sortedByDescending { records.getJSONObject(it).getLong("time") }
        for (old in all.drop(32)) {
            records.remove(old)
            notices.cancel(old, NOTICE)
        }
        prefs.edit(commit = mail != null) { putString("seen", seen).putString("routes", records.toString()) }
        return true
    }

    fun take(ticket: String, now: Long = System.currentTimeMillis()): Room? {
        if (!enabled || Policy.ticket(ticket).isEmpty()) return null
        val records = routes
        for (key in records.keys()) {
            val route = records.getJSONObject(key)
            if (route.optString("ticket") != ticket) continue
            records.remove(key)
            notices.cancel(key, NOTICE)
            prefs.edit(commit = route.has("mail")) { putString("routes", records.toString()) }
            if (now - route.optLong("time") !in 0..86400000L) return null
            if (route.has("mail")) {
                val mail = route.optJSONObject("mail") ?: return null
                val session = InvitationClock(app).scope() ?: return null // digest of owner and current login
                val event = Policy.ticket(mail.optString("eventId"))
                if (event.isEmpty() || mail.optString("session") != session || mail.optLong("expires") <= now ||
                    route.optString("kind") != "thread" || !route.optBoolean("remote")) return null
                return Room("thread", route.getString("room"), owner, true, event)
            }
            return Room(route.getString("kind"), route.getString("room"), owner, route.optBoolean("remote"))
        }
        return null
    }

    private fun notification(ticket: String, name: String, message: Arrival, count: Int): Notification {
        val route = Intent(app, MainActivity::class.java).setAction("com.projectsnow.mobile.INBOX")
            .setIdentifier(ticket).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            .putExtra("ticket", ticket)
        val open = PendingIntent.getActivity(app, 0, route, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val generic = Notification.Builder(app, CHANNEL).setSmallIcon(R.drawable.ic_notice)
            .setContentTitle("小吉终端").setContentText("你有一条新消息").setContentIntent(open).setAutoCancel(true).build()
        return Notification.Builder(app, CHANNEL)
            .setSmallIcon(R.drawable.ic_notice).setCategory(Notification.CATEGORY_MESSAGE)
            .setNumber(count)
            .setContentTitle(when {
                count == 1 -> name + "发来一条消息"
                message.kind == "group" -> "群聊收到 ${count} 条消息"
                else -> "${name}发来 ${count} 条消息"
            })
            .setContentText(if (message.kind == "group") "点击查看群聊" else "点击查看对话")
            .setContentIntent(open).setAutoCancel(true)
            .setVisibility(Notification.VISIBILITY_PRIVATE).setPublicVersion(generic)
            .setWhen(message.at).setShowWhen(true).setTimeoutAfter(86400000L)
            .apply {
                if (message.kind == "group" && count > 1) return@apply
                val avatar = "resident/media/2026.09.09.character.1/avatars/" + message.sender + "-96.webp"
                runCatching { app.assets.open(avatar).use { BitmapFactory.decodeStream(it) } }.getOrNull()?.let { setLargeIcon(it) }
            }.build()
    }

    companion object {
        const val CHANNEL = "snow.messages"
        const val NOTICE = 5517
    }
}
