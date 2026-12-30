package com.projectsnow.mobile

import android.util.JsonReader
import android.util.JsonToken
import java.io.InputStream
import java.time.Instant

internal data class ReadBatch(
    val cursor: String, val messages: List<Arrival> = emptyList(), val reset: Boolean = false,
    val more: Boolean = false, val retry: Boolean = false
)

/** Parse only the account check and message metadata. Skip the contents of
 * messages, profile fields, provider configuration, snapshots and attachments.
 */
internal object RecordAlerts {
    private inline fun JsonReader.fields(consume: (String) -> Unit) {
        beginObject()
        while (hasNext()) consume(nextName())
        endObject()
    }

    private inline fun JsonReader.items(consume: () -> Unit) {
        beginArray()
        while (hasNext()) consume()
        endArray()
    }

    private fun JsonReader.text(): String {
        if (peek() == JsonToken.STRING || peek() == JsonToken.NUMBER) return nextString().take(200)
        skipValue()
        return ""
    }

    fun session(input: InputStream, owner: String, requiresCloud: Boolean = true): String? {
        var matched = false
        var signedIn = false
        var sync = false
        var account = ""
        var sid = ""
        var closing = false
        JsonReader(input.reader()).use { r ->
            r.fields { key ->
                when (key) {
                    "signed_in" -> signedIn = r.nextBoolean()
                    "history_scope" -> account = r.text()
                    "session_id" -> sid = r.text()
                    "account" -> if (r.peek() == JsonToken.BEGIN_OBJECT) r.fields { prop ->
                        if (prop == "purge_after_ms" && r.peek() != JsonToken.NULL) closing = true
                        r.skipValue()
                    } else r.skipValue()
                    "records" -> if (requiresCloud) r.fields { prop ->
                        when (prop) {
                            "enabled" -> sync = r.nextBoolean()
                            "owner_tag" -> matched = r.text() == owner
                            else -> r.skipValue()
                        }
                    } else r.skipValue()
                    else -> r.skipValue()
                }
            }
        }
        return sid.takeIf { signedIn && !closing && (!requiresCloud || sync && matched) &&
            account == owner && Arrival.ownerTag.matches(owner) &&
            Policy.ticket(it).isNotEmpty() }
    }

    private data class Entry(
        var key: String = "", var id: String = "", var sender: String = "", var group: String = "",
        var role: String = "", var status: String = "", var source: String = "chat", var at: Long = 0L,
        var content: Boolean = false, var excluded: Boolean = false
    ) {
        var bubbles = 1
        fun arrival(stream: String): Arrival? {
            if (id.isEmpty() || key != "m:$id" || !content || excluded) return null
            // Account letters have a separate permit, receipt and event-bound
            // tap. Never claim their fingerprint here, even on older copies
            // with no source. Only explicit reminders may share that prefix.
            if (source != "proactive_reminder" && (source != "chat" || id.startsWith("proactive:"))) return null
            return when {
                stream == "thread:$sender" && role == "assistant" && status == "sent" -> Arrival("thread", sender, sender, id, at, bubbles = bubbles)
                stream == "group:$group" && role == "character" && status == "final" -> Arrival("group", group, sender, id, at, bubbles = bubbles)
                else -> null
            }
        }
    }

    private fun entry(r: JsonReader): Entry {
        val value = Entry()
        r.fields { key ->
            if (key == "id") value.key = r.text()
            else if (key != "data" || r.peek() != JsonToken.BEGIN_OBJECT) r.skipValue()
            else r.fields { name ->
                when (name) {
                    "id" -> value.id = r.text()
                    "characterId" -> value.sender = r.text()
                    "groupId" -> value.group = r.text()
                    "role" -> value.role = r.text()
                    "status" -> value.status = r.text()
                    "bubbles" -> if (r.peek() == JsonToken.NUMBER) value.bubbles = Arrival.bubbles(r.nextDouble()) else r.skipValue()
                    "createdAt" -> {
                        val at = r.text()
                        value.at = at.toLongOrNull() ?: runCatching { Instant.parse(at).toEpochMilli() }.getOrDefault(0L)
                    }
                    // Older rows can lack either channel field. Every present
                    // marker must agree, regardless of JSON field order.
                    "channel", "communicationChannel" -> if (r.text() != "text") value.excluded = true
                    "imported", "partial", "createdAtEstimated" -> when (r.peek()) {
                        JsonToken.BOOLEAN -> if (r.nextBoolean()) value.excluded = true
                        JsonToken.NULL -> r.skipValue()
                        else -> { r.skipValue(); value.excluded = true }
                    }
                    "source" -> value.source = r.text()
                    "contentBlocks" -> if (r.peek() == JsonToken.BEGIN_ARRAY) r.items {
                        value.content = true
                        r.skipValue()
                    } else r.skipValue()
                    else -> r.skipValue()
                }
            }
        }
        return value
    }

    fun read(input: InputStream, from: String, ownSession: String, pending: List<Arrival> = emptyList()): ReadBatch {
        var cursor = ""
        var reset = false
        var more = false
        val cleared = mutableMapOf<String,Long>()
        val latest = linkedMapOf<String, Arrival?>()
        JsonReader(input.reader()).use { r ->
            r.fields { key ->
                when (key) {
                    "cursor" -> cursor = r.text()
                    "reset" -> reset = r.nextBoolean()
                    "more" -> more = r.nextBoolean()
                    "clears" -> r.items {
                        var stream = ""
                        var at = Long.MAX_VALUE
                        r.fields { field ->
                            when (field) {
                                "stream_id" -> stream = r.text()
                                "cleared_ms" -> at = r.text().toLongOrNull() ?: Long.MAX_VALUE
                                else -> r.skipValue()
                            }
                        }
                        cleared[stream] = maxOf(cleared[stream] ?: 0L, at)
                    }
                    "blocks" -> r.items {
                        var stream = ""
                        var origin = ""
                        val rows = mutableListOf<Entry>()
                        r.fields { name ->
                            when (name) {
                                "stream_id" -> stream = r.text()
                                "origin" -> origin = r.text()
                                "records" -> r.items {
                                    val item = entry(r)
                                    if (item.key.startsWith("m:")) rows += item
                                }
                                else -> r.skipValue()
                            }
                        }
                        for (row in rows) {
                            val token = digest(stream + "|" + row.key.removePrefix("m:"))
                            // A tombstone, own-device write or ineligible replacement
                            // also retires an earlier version from a preceding page.
                            latest[token] = if (origin == ownSession || Policy.ticket(origin).isEmpty()) null
                                else row.arrival(stream)
                        }
                    }
                    else -> r.skipValue()
                }
            }
            check(r.peek() == JsonToken.END_DOCUMENT)
        }
        if (reset || cursor.substringBefore('.') != from.substringBefore('.')) return ReadBatch("", reset = true)
        require(Arrival.watermark(cursor))
        if (!Arrival.newer(cursor, from)) {
            require(!more && cursor == from)
            return ReadBatch(from, pending)
        }
        val retained = pending.filter { it.destination !in cleared && it.fingerprint !in latest }
        val added = latest.values.filterNotNull().filter { it.at > (cleared[it.destination] ?: 0L) }
        return ReadBatch(cursor, retained + added, more = more)
    }

    // Older servers can return a large single page. Reserve the whole 8 MiB
    // request ceiling before starting another one. The wall budget is checked
    // between requests; PhoneRequest also applies bounded socket timeouts.
    private const val PAGE = 8 * 1024 * 1024
    private const val BUDGET = 24 * 1024 * 1024
    internal const val PAGE_LIMIT = 16
    fun collect(from: String, session: String, pending: List<Arrival>, current: () -> Boolean,
                compact: (List<Arrival>) -> List<Arrival>, elapsed: () -> Long = android.os.SystemClock::elapsedRealtime,
                fetch: (String) -> ByteArray): ReadBatch {
        val start = elapsed()
        var remaining = BUDGET
        var batch = ReadBatch(from, pending, more = true)
        repeat(PAGE_LIMIT) {
            check(current())
            if (it > 0 && (remaining < PAGE || elapsed() - start >= 30000L)) return batch
            val next = try {
                val bytes = fetch(batch.cursor)
                require(bytes.size <= PAGE)
                remaining -= bytes.size
                read(bytes.inputStream(), batch.cursor, session, batch.messages)
            } catch (failure: Exception) {
                if (it == 0 || !current() || failure is StatusFailure && failure.status in setOf(401,403)) throw failure
                return batch.copy(retry = true)
            }
            check(current())
            if (next.reset) return next
            batch = next.copy(messages = compact(next.messages))
            if (!batch.more) return batch
        }
        return batch
    }
}
