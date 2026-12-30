package com.projectsnow.mobile

import java.security.MessageDigest
import java.time.Instant
import java.time.LocalTime
import java.time.ZoneId

/** A real delivered record, with neither conversation text nor a credential. */
internal data class Arrival(
    val kind: String, val room: String, val sender: String,
    val id: String, val at: Long, val muted: Boolean = false,
    private val savedFingerprint: String? = null, val bubbles: Int = 1
) {
    val destination get() = "$kind:$room"
    val fingerprint get() = savedFingerprint ?: digest("$destination|$id")

    fun valid(since: Long, now: Long): Boolean {
        if (muted || !address.matches(room) || !address.matches(sender) || !identifier.matches(id)) return false
        if (kind != "group" && (kind != "thread" || sender != room)) return false
        // Old backfills, edits of historical messages and wildly incorrect clocks
        // must not produce a burst of alerts when a long-idle phone wakes up.
        return at in maxOf(since, now - 6 * 3600000L)..(now + 120000L)
    }

    companion object {
        val address = Regex("[a-zA-Z0-9_-]{1,96}")
        private val identifier = Regex("[a-zA-Z0-9_.:-]{1,180}")
        val ownerTag = Regex("[0-9a-f]{64}")
        fun bubbles(value: Any?) = (value as? Number)?.let { number ->
            number.toInt().takeIf { it in 1..8 && it.toDouble() == number.toDouble() }
        } ?: 1
        private val cursor = Regex("[0-9a-f]{12}\\.[0-9]{1,19}")
        fun watermark(value: String) = cursor.matches(value) && value.substringAfter('.').toLongOrNull() != null
        fun newer(value: String, previous: String) = watermark(value) && (!watermark(previous) ||
            value.substringBefore('.') != previous.substringBefore('.') ||
            value.substringAfter('.').toLong() > previous.substringAfter('.').toLong())

        fun name(value: String): String = value.filterNot {
            it.isISOControl() || Character.getType(it) == Character.FORMAT.toInt() ||
                it == '\u2028' || it == '\u2029'
        }.trim().take(32)
    }
}

internal fun digest(value: String): String = MessageDigest.getInstance("SHA-256")
    .digest(value.toByteArray(Charsets.UTF_8)).joinToString("") { (it.toInt() and 255).toString(16).padStart(2, '0') }

internal data class QuietTime(
    val enabled: Boolean = true, val start: String = "00:00", val end: String = "08:00", val zone: String = "local"
) {
    fun resumes(at: Long, deviceZone: ZoneId = ZoneId.systemDefault()): Long {
        if (!includes(at, deviceZone)) return at
        // Follow real instants rather than assuming a 24-hour civil day.
        // A skipped or repeated minute must never move delivery into quiet.
        var next = at - Math.floorMod(at, 60000L)
        repeat(26 * 60) {
            next += 60000L
            if (!includes(next, deviceZone)) return next
        }
        return next
    }

    fun includes(at: Long, deviceZone: ZoneId = ZoneId.systemDefault()): Boolean {
        if (!enabled) return false
        val selected = if (zone == "local") deviceZone else runCatching { ZoneId.of(zone) }.getOrDefault(deviceZone)
        val time = Instant.ofEpochMilli(at).atZone(selected).toLocalTime()
        if (start == end || !clock.matches(start) || !clock.matches(end)) return time.hour < 8
        val from = LocalTime.parse(start)
        val until = LocalTime.parse(end)
        return if (from < until) time >= from && time < until else time >= from || time < until
    }

    companion object {
        private val clock = Regex("(?:[01][0-9]|2[0-3]):[0-5][0-9]")
    }
}
