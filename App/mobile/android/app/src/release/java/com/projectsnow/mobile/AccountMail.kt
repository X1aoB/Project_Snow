package com.projectsnow.mobile

import android.util.JsonReader
import android.util.JsonToken
import java.io.InputStream
import java.time.ZoneId

internal data class LetterPermit(val until: Long, val hours: QuietTime)
internal class LetterReceipt(val seq: Long, val eventId: String, val arrival: Arrival) {
    val event = digest(eventId)
}
internal data class LetterBatch(val items: List<LetterReceipt>, val more: Boolean)

/** Skip the envelope and all content. The WebView alone stores letters.
 * Only a pending, session-bound tap needs the event ID. The cursor keeps
 * digests. Message IDs deduplicate across here, the live bridge and record sync. */
internal object AccountMail {
    private val hours = Regex("(?:(?:[01][0-9]|2[0-3]):[0-5][0-9]-(?:[01][0-9]|2[0-3]):[0-5][0-9])?")
    private inline fun JsonReader.fields(consume: (String) -> Unit) {
        val names = mutableSetOf<String>()
        beginObject()
        while (hasNext()) {
            val key = nextName()
            require(names.add(key))
            consume(key)
        }
        endObject()
    }
    private fun JsonReader.positive(): Long {
        require(peek() == JsonToken.NUMBER)
        return nextString().toLong().also { require(it > 0) }
    }

    fun permission(stream: InputStream): LetterPermit? = JsonReader(stream.reader()).use { r ->
        var enabled: Boolean? = null
        var expires = 0L
        var zone = ""
        var quiet: String? = null
        r.fields { key ->
            when (key) {
                "enabled" -> enabled = r.nextBoolean()
                "expires_ms" -> expires = r.positive()
                "zone" -> zone = r.nextString()
                "quiet" -> quiet = r.nextString()
                else -> r.skipValue()
            }
        }
        require(r.peek() == JsonToken.END_DOCUMENT && enabled != null)
        if (enabled != true) return null
        val clock = requireNotNull(quiet)
        require(expires > 0 && hours.matches(clock) && zone.length in 1..80)
        ZoneId.of(zone)
        val start = clock.substringBefore('-')
        val end = clock.substringAfter('-')
        require(clock.isEmpty() || start != end)
        LetterPermit(expires, QuietTime(clock.isNotEmpty(), start, end, zone))
    }

    fun read(stream: InputStream, after: Long): LetterBatch = JsonReader(stream.reader()).use { r ->
        val items = mutableListOf<LetterReceipt>()
        var more: Boolean? = null
        var present = false
        r.fields { name ->
            when (name) {
                "more" -> more = r.nextBoolean()
                "items" -> {
                    present = true
                    r.beginArray()
                    while (r.hasNext()) {
                        require(items.size < 50)
                        val item = item(r)
                        require(item.seq > (items.lastOrNull()?.seq ?: after))
                        items.add(item)
                    }
                    r.endArray()
                }
                else -> r.skipValue()
            }
        }
        require(present && (more == false || items.isNotEmpty()) && r.peek() == JsonToken.END_DOCUMENT)
        LetterBatch(items, requireNotNull(more))
    }

    private fun item(r: JsonReader): LetterReceipt {
        var seq = 0L
        var event = ""
        var request = ""
        var message = ""
        var sender = ""
        var at = 0L
        var completed = false
        var letter = false
        var bubbles = 0
        r.fields { name ->
            when (name) {
                "seq" -> seq = r.positive()
                "event_id" -> event = Policy.ticket(r.nextString())
                "request_id" -> request = Policy.ticket(r.nextString())
                "message_id" -> message = r.nextString()
                "created_ms" -> at = r.positive()
                "character_id" -> sender = r.nextString()
                "source" -> letter = r.nextString() == "letter"
                "status" -> completed = r.nextString() == "completed"
                "content_blocks" -> {
                    r.beginArray()
                    while (r.hasNext()) r.fields { field ->
                        if (field != "type") r.skipValue()
                        else if (r.nextString() in setOf("message", "sticker")) bubbles++
                    }
                    r.endArray()
                }
                else -> r.skipValue()
            }
        }
        require(seq > 0 && event.isNotEmpty() && request.isNotEmpty() && message == "proactive:$request" &&
            at > 0 && completed && letter && Arrival.address.matches(sender))
        return LetterReceipt(seq, event, Arrival("thread", sender, sender, message, at, bubbles = Arrival.bubbles(bubbles)))
    }
}
