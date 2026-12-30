package com.projectsnow.mobile

import android.Manifest
import android.app.Application
import android.app.Notification
import android.app.NotificationManager
import android.app.job.JobScheduler
import android.app.job.JobInfo
import android.content.Context
import java.time.Instant
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35, 36, 37])
@ConscryptMode(ConscryptMode.Mode.OFF)
class PhoneInboxTest {
    private val app get() = RuntimeEnvironment.getApplication() as Application
    private val notices get() = app.getSystemService(NotificationManager::class.java)
    private val jobs get() = app.getSystemService(JobScheduler::class.java)
    private val owner = "b".repeat(64)
    private val now = Instant.parse("2026-12-16T03:23:45Z").toEpochMilli()
    private val direct = Arrival("thread", "char1", "char1", "msg-1", now)
    private val group = Arrival("group", "g1", "char2", "req-1:0", now)
    private val inbox get() = PhoneInbox(app)
    private val origin = "054a8344-268a-4bad-87b4-c34fb82b4c61"
    private val session = "104b8345-268a-4bad-87b4-c34fb82b4c61"
    private val before = "adaf36523d14.7"
    private val after = "adaf36523d14.9"

    private fun scope(id: String = owner) = JSONObject().put("owner", id).put("enabled", true)
        .put("actors", JSONArray("""[["char1","胧嫣"],["char2","奈利德"]]"""))
        .put("quiet", JSONObject().put("enabled", false)).put("muted", JSONArray())

    @Before fun setup() {
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        inbox.clear()
        assertTrue(inbox.scope(scope()))
    }

    @Test fun nameAndAvatarNotificationHasNoContentOrVisibleReceiptOnLockScreen() {
        assertFalse(inbox.deliver(direct, owner, now = now))
        assertTrue(inbox.enable(true, now = now))
        assertTrue(inbox.deliver(direct, owner, now = now))
        assertFalse(inbox.deliver(direct, owner, now = now))
        val notification = notices.activeNotifications.single().notification
        assertEquals(PhoneInbox.CHANNEL, notification.channelId)
        assertEquals("胧嫣发来一条消息", notification.extras.getCharSequence(Notification.EXTRA_TITLE).toString())
        assertEquals("点击查看对话", notification.extras.getCharSequence(Notification.EXTRA_TEXT).toString())
        assertEquals(Notification.VISIBILITY_PRIVATE, notification.visibility)
        assertEquals("小吉终端", notification.publicVersion.extras.getCharSequence(Notification.EXTRA_TITLE).toString())
        assertEquals("你有一条新消息", notification.publicVersion.extras.getCharSequence(Notification.EXTRA_TEXT).toString())
        val tap = shadowOf(notification.contentIntent).savedIntent
        assertEquals("com.projectsnow.mobile.INBOX", tap.action)
        assertEquals(setOf("ticket"), tap.extras!!.keySet())
        val ticket = tap.getStringExtra("ticket")!!
        assertEquals(ticket, Policy.ticket(ticket))
        assertNull(inbox.take("untrusted", now))
        assertEquals(Room("thread", "char1", owner, false), inbox.take(ticket, now))
        assertNull(inbox.take(ticket, now))
        assertTrue(notices.activeNotifications.isEmpty())
    }

    @Test fun mutedReadQuietExpiredAndReplayedMessagesStaySilent() {
        assertTrue(inbox.enable(true, now = now - 100))
        assertFalse(inbox.deliver(direct, owner, reading = true, now = now))
        assertFalse(inbox.deliver(direct, owner, now = now))
        assertFalse(inbox.deliver(direct.copy(id = "older", at = now - 150), owner, now = now))
        assertFalse(inbox.deliver(group, "a".repeat(64), now = now))
        assertTrue(inbox.scope(scope().put("muted", JSONArray().put("g1"))))
        assertFalse(inbox.deliver(group, owner, now = now))
        assertTrue(inbox.scope(scope().put("quiet", JSONObject().put("timeZone", "UTC"))))
        assertFalse(inbox.deliver(direct.copy(id = "quiet"), owner, now = now))
        assertFalse(inbox.deliver(direct.copy(id = "fromLastNight"), owner, now = now + 5 * 3600000L))
        assertTrue(notices.activeNotifications.isEmpty())
    }

    @Test fun bubbleReceiptsSurvivePaginationAndNotificationFailureDoesNotCommitOrAdvance() {
        inbox.enable(true, true, now)
        assertTrue(inbox.acceptCursor(owner, before))
        val eight = direct.copy(bubbles = 8)
        val next = "adaf36523d14.11"
        inbox.finish(inbox.checkpoint()!!, ReadBatch(after, listOf(eight), more = true), now)
        assertEquals(8, inbox.pending().single().bubbles)
        val batch = ReadBatch(next, inbox.pending() + listOf(eight, direct.copy(id = "two", bubbles = 2)))
        val blocked = PhoneInbox(app) { _, _, _, _ -> throw SecurityException() }
        blocked.finish(blocked.checkpoint()!!, batch, now)
        assertEquals(after, inbox.checkpoint()!!.cursor)
        assertTrue(notices.activeNotifications.isEmpty())
        inbox.finish(inbox.checkpoint()!!, batch, now)
        assertEquals(next, inbox.checkpoint()!!.cursor)
        val rendered = notices.activeNotifications.single().notification
        assertEquals(10, rendered.number)
        assertEquals("胧嫣发来 10 条消息", rendered.extras.getCharSequence(Notification.EXTRA_TITLE))
        assertEquals(0, rendered.publicVersion.number)
        assertFalse(inbox.deliver(eight, owner, now = now))
        assertFalse(inbox.deliver(direct.copy(id = "two"), owner, now = now))
        val old = shadowOf(rendered.contentIntent).savedIntent.getStringExtra("ticket")!!
        val pending = direct.copy(id = "three", bubbles = 9)
        assertFalse(blocked.deliver(pending, owner, now = now))
        assertEquals(Room("thread", "char1", owner, true), inbox.take(old, now))
        assertTrue(inbox.deliver(pending, owner, now = now))
        assertEquals(1, notices.activeNotifications.single().notification.number)
        for (invalid in listOf(null, 0, 1.25, 100L, "3", true)) assertEquals(1, Arrival.bubbles(invalid))
    }

    @Test fun replacementPerConversationAndRevocationOnAccountChange() {
        inbox.enable(true, true, now)
        assertTrue(inbox.deliver(group, owner, now = now))
        val first = shadowOf(notices.activeNotifications.single().notification.contentIntent).savedIntent.getStringExtra("ticket")!!
        assertTrue(inbox.deliver(group.copy(id = "req-1:1"), owner, now = now))
        assertEquals(1, notices.activeNotifications.size)
        assertNull(inbox.take(first, now))
        val second = shadowOf(notices.activeNotifications.single().notification.contentIntent).savedIntent.getStringExtra("ticket")!!
        assertEquals("群聊收到 2 条消息",
            notices.activeNotifications.single().notification.extras.getCharSequence(Notification.EXTRA_TITLE).toString())
        assertTrue(inbox.deliver(direct, owner, now = now))
        assertEquals(2, notices.activeNotifications.size)
        assertTrue(inbox.scope(scope("a".repeat(64))))
        assertTrue(notices.activeNotifications.isEmpty())
        assertFalse(inbox.enabled)
        assertNull(inbox.take(second, now))
    }

    @Test fun onlyAnActiveUndismissedRoomCardCarriesItsBubbleCountAcrossJobs() {
        inbox.enable(true, true, now)
        fun post(id: String, remote: Boolean = false) =
            inbox.deliver(direct.copy(id = id, bubbles = 3), owner, remote = remote, now = now)
        fun card() = notices.activeNotifications.single().notification
        fun ticket() = shadowOf(card().contentIntent).savedIntent.getStringExtra("ticket")!!
        assertTrue(post("first", remote = true))
        val old = ticket()
        assertEquals(3, card().number)
        assertTrue(post("second"))
        assertEquals(6, card().number)
        assertEquals("胧嫣发来 6 条消息", card().extras.getCharSequence(Notification.EXTRA_TITLE))
        assertNull(inbox.take(old, now))
        assertFalse(post("second"))
        assertEquals(6, card().number)
        assertEquals(0, card().publicVersion.number)
        assertEquals(Room("thread", direct.room, owner, true), inbox.take(ticket(), now))
        assertTrue(post("third"))
        assertEquals(3, card().number)
        notices.cancel(digest(direct.destination), PhoneInbox.NOTICE)
        assertTrue(post("fourth"))
        assertEquals(3, card().number)
        assertTrue(inbox.read("group", direct.room))
        assertFalse(inbox.read("all", direct.room))
        assertFalse(inbox.read("thread", "bad/path"))
        assertEquals(3, card().number)
        assertTrue(inbox.read(direct.kind, direct.room))
        assertTrue(notices.activeNotifications.isEmpty())
        assertFalse(post("fourth"))
        assertTrue(post("fifth"))
        assertEquals(3, card().number)
        assertFalse(inbox.deliver(direct, owner, reading = true, now = now))
        assertTrue(notices.activeNotifications.isEmpty())
        assertTrue(post("sixth"))
        assertTrue(inbox.deliver(group, owner, now = now))
        assertTrue(inbox.read("all", ""))
        assertTrue(notices.activeNotifications.isEmpty())
        assertFalse(inbox.deliver(group, owner, now = now))
        assertTrue(post("seventh"))
        assertEquals(3, card().number)
        assertTrue(inbox.scope(scope("c".repeat(64))))
        assertTrue(inbox.enable(true, now = now))
        assertTrue(inbox.deliver(direct, "c".repeat(64), now = now))
        assertEquals(1, card().number)
    }

    @Test fun readingAPendingCloudBatchSuppressesOnlyTheAcknowledgedRoom() {
        inbox.enable(true, true, now)
        assertTrue(inbox.acceptCursor(owner, before))
        val rows = listOf(group.copy(bubbles = 6), direct.copy(bubbles = 3))
        inbox.finish(inbox.checkpoint()!!, ReadBatch(after, rows, more = true), now)
        assertTrue(inbox.read(group.kind, group.room))
        inbox.finish(inbox.checkpoint()!!, ReadBatch("adaf36523d14.10", inbox.pending() + rows), now)
        assertEquals(3, notices.activeNotifications.single().notification.number)
    }

    @Test fun backgroundJobStartsOnlyWithPermissionConsentAndWebWatermark() {
        assertFalse(inbox.acceptCursor(owner, before))
        assertTrue(inbox.enable(true, false, now))
        assertFalse(inbox.acceptCursor(owner, before))
        assertTrue(inbox.enable(true, true, now))
        assertNull(jobs.getPendingJob(MessageJob.ID))
        assertFalse(inbox.acceptCursor("a".repeat(64), before))
        assertTrue(inbox.acceptCursor(owner, before))
        val old = inbox.checkpoint()!!
        val job = jobs.getPendingJob(MessageJob.ID)!!
        assertFalse(job.isPeriodic)
        assertTrue(job.isPersisted)
        assertEquals(JobInfo.NETWORK_TYPE_ANY, job.networkType)
        assertEquals(JobInfo.BACKOFF_POLICY_EXPONENTIAL, job.backoffPolicy)
        assertEquals(120000L, job.initialBackoffMillis)
        assertEquals(setOf(MessageJob.DUE), job.extras.keySet())
        assertFalse(inbox.acceptCursor(owner, "adaf36523d14.4"))
        assertTrue(inbox.acceptCursor(owner, after))
        inbox.finish(old, ReadBatch("adaf36523d14.15", listOf(group.copy(at = System.currentTimeMillis()))))
        assertEquals(after, inbox.checkpoint()!!.cursor)
        assertTrue(notices.activeNotifications.isEmpty())
        inbox.finish(inbox.checkpoint()!!, ReadBatch("", reset = true))
        assertNull(inbox.checkpoint())
        assertNull(jobs.getPendingJob(MessageJob.ID))
        inbox.enable(false)
        assertFalse(inbox.acceptCursor(owner, after))
    }

    @Test fun backgroundBatchNeverAttributesGroupTotalToOneSenderOrReplaysIt() {
        val received = System.currentTimeMillis()
        inbox.enable(true, true, received - 100)
        assertTrue(inbox.acceptCursor(owner, before))
        val old = inbox.checkpoint()!!
        val earlier = group.copy(sender = "char1", id = "msg:0", at = received - 50)
        val latest = group.copy(id = "msg:1", at = received)
        val batch = ReadBatch(after, listOf(latest, direct.copy(at = received), earlier))
        inbox.finish(old, batch)
        assertEquals(after, inbox.checkpoint()!!.cursor)
        assertEquals(2, notices.activeNotifications.size)
        val notification = notices.activeNotifications.single {
            it.notification.extras.getCharSequence(Notification.EXTRA_TITLE).toString() == "群聊收到 2 条消息"
        }.notification
        assertEquals(2, notification.number)
        assertNull(notification.getLargeIcon())
        val ticket = shadowOf(notification.contentIntent).savedIntent.getStringExtra("ticket")!!
        assertEquals(Room("group", group.room, owner, true), inbox.take(ticket, received + 1000))
        inbox.finish(old, batch)
        assertFalse(inbox.deliver(latest, owner, now = received + 1000))
        assertEquals(1, notices.activeNotifications.size)
        inbox.enable(false)
        assertTrue(notices.activeNotifications.isEmpty())
    }

    @Test fun visibilityChangesKeepTheDeadlineAndReopeningRestoresOnlyRemainingTime() {
        assertTrue(inbox.enable(true, true))
        assertTrue(inbox.waitingForCursor)
        assertTrue(inbox.acceptCursor(owner, before))
        val due = inbox.due
        val job = jobs.getPendingJob(MessageJob.ID)!!
        assertEquals(MessageJob.INTERVAL, job.minLatencyMillis)
        repeat(8) { inbox.refresh(due - 10000L + it) }
        assertTrue(inbox.scope(scope()))
        assertTrue(inbox.acceptCursor(owner, after))
        assertEquals(due, inbox.due)
        assertEquals(due, jobs.getPendingJob(MessageJob.ID)!!.extras.getLong(MessageJob.DUE))
        jobs.cancelAll() // reboot or OS scheduling loss; no app wake or boot permission
        PhoneInbox(app).refresh(due - 5432L)
        assertEquals(5432L, jobs.getPendingJob(MessageJob.ID)!!.minLatencyMillis)
        jobs.cancelAll()
        PhoneInbox(app).refresh(due + 3600000L)
        assertEquals(0L, jobs.getPendingJob(MessageJob.ID)!!.minLatencyMillis)
        assertEquals(0L, inbox.checkedAt)
        val checked = due + 3600100L
        inbox.finish(inbox.checkpoint()!!, ReadBatch(after), checked)
        assertEquals(checked, inbox.checkedAt)
        assertEquals(checked + MessageJob.INTERVAL, inbox.due)
        assertEquals(inbox.due, jobs.getPendingJob(MessageJob.ID)!!.extras.getLong(MessageJob.DUE))
        inbox.clear()
        assertNull(jobs.getPendingJob(MessageJob.ID))
        assertEquals(0L, inbox.due)
    }

    @Test fun permissionRevocationAndAccountChangePreventLateDeliveryAndCancelJobs() {
        assertTrue(inbox.enable(true, true))
        assertTrue(inbox.acceptCursor(owner, before))
        val previous = inbox.checkpoint()!!
        shadowOf(app).denyPermissions(Manifest.permission.POST_NOTIFICATIONS)
        inbox.refresh()
        assertNull(inbox.checkpoint())
        assertNull(jobs.getPendingJob(MessageJob.ID))
        val batch = ReadBatch(after,listOf(direct.copy(at = System.currentTimeMillis())))
        inbox.finish(previous,batch)
        assertTrue(notices.activeNotifications.isEmpty())
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        inbox.refresh()
        assertNotNull(jobs.getPendingJob(MessageJob.ID))
        inbox.scope(scope("c".repeat(64)))
        inbox.finish(previous,batch)
        assertNull(jobs.getPendingJob(MessageJob.ID))
        assertTrue(notices.activeNotifications.isEmpty())
        assertFalse(inbox.synced)
        assertEquals(0L, inbox.due)
    }

    @Test fun signedInAccountAndRecordOwnerMustMatch() {
        val meta = JSONObject().put("signed_in", true).put("session_id", session).put("history_scope", owner)
        val records = JSONObject().put("enabled", true).put("owner_tag", owner)
        meta.put("records", records)
        fun check() = RecordAlerts.session(meta.toString().byteInputStream(), owner)
        assertEquals(session, check())
        records.put("enabled", false)
        assertNull(check())
        records.put("enabled", true).put("owner_tag", "b")
        assertNull(check())
        records.put("owner_tag", owner)
        meta.put("history_scope", "c")
        assertNull(check())
        meta.put("history_scope", owner).put("signed_in", false)
        assertNull(check())
    }

    @Test fun mutedUnknownStaleAndSeenArrivalsDoNotConsumeTheFiveRoomBudget() {
        val stamp = System.currentTimeMillis()
        val skip = (0..8).map { "muted$it" }
        inbox.scope(scope().put("muted",JSONArray(skip)))
        inbox.enable(true, true, stamp - 100)
        inbox.acceptCursor(owner, before)
        val repeated = group.copy(room = "old", at = stamp)
        assertFalse(inbox.deliver(repeated, owner, reading = true, now = stamp))
        val good = group.copy(room = "good", at = stamp - 30)
        val batch = listOf(good, good.copy(sender = "unknown", id = "z", at = stamp), repeated,
            group.copy(room = "too-old", at = stamp - 500), direct.copy(at = stamp - 50)) +
            skip.map { group.copy(room = it, at = stamp) }
        inbox.finish(inbox.checkpoint()!!, ReadBatch(after, batch), stamp)
        assertEquals(2, notices.activeNotifications.size)
        assertEquals(after, inbox.checkpoint()!!.cursor)
        assertEquals(stamp + MessageJob.INTERVAL, inbox.due)
        assertFalse(inbox.deliver(good, owner, now = stamp))
        notices.cancelAll()
        inbox.finish(inbox.checkpoint()!!, ReadBatch("adaf36523d14.10", batch), stamp)
        assertTrue(notices.activeNotifications.isEmpty())
    }

    @Test fun cloudScanExcludesLocalSessionHistoryEditsTombstonesAndGatherings() {
        fun record(id: String, role: String = "assistant", extra: String = "") =
            """{"id":"m:$id","v":1,"data":{"id":"$id","role":"$role","characterId":"char1","status":"sent","createdAt":$now,"contentBlocks":[{"type":"message","text":"fixture"}]$extra}}"""
        val row = """{"id":"m:req-1:0","data":{"id":"req-1:0","groupId":"g1","role":"character","characterId":"char2","status":"final","createdAt":"2026-12-16T03:23:45Z","contentBlocks":[{}]}}"""
        fun block(records: String, stream: String = "thread:char1", from: String = origin) =
            """{"records":[$records],"stream_id":"$stream","origin":"$from"}"""
        val blocks = listOf(
            block(record("msg-1")), block(row, "group:g1"), block(record("own"), from = session),
            block(record("wrong"), "thread:char2"), block(record("local", "user")),
            block(record("merged"), from = "merged"), block(record("removed")),
            block("""{"id":"m:removed","data":null}"""),
            block(record("import", extra = ""","imported":true""")),
            block(record("mail", extra = ""","source":"letter"""")),
            block(record("proactive:legacy")),
            block(record("proactive:mislabeled", extra = ""","source":"chat"""")),
            block(record("proactive:reminder", extra = ""","source":"proactive_reminder"""")),
            block(record("stage", extra = ""","communicationChannel":"in_person""""))
        )
        fun result(reset: Boolean) = RecordAlerts.read(
            """{"reset":$reset,"cursor":"$after","blocks":[${blocks.joinToString()}]}""".byteInputStream(), before, session
        )
        assertEquals(ReadBatch(after, listOf(direct, group, direct.copy(id = "proactive:reminder"))), result(false))
        assertTrue(result(true).reset)
        assertTrue(result(true).messages.isEmpty())
    }

    @Test fun cloudScanRequiresAllExplicitChannelAndCompletionFlagsToAgree() {
        fun read(vararg markers: Pair<String, Any>): List<Arrival> {
            val body = JSONObject(page(9, false, direct.id).decodeToString())
            val data = body.getJSONArray("blocks").getJSONObject(0)
                .getJSONArray("records").getJSONObject(0).getJSONObject("data")
            for ((name, value) in markers) data.put(name, value)
            return RecordAlerts.read(body.toString().byteInputStream(), before, session).messages
        }
        assertEquals(listOf(direct), read())
        assertEquals(listOf(direct), read("communicationChannel" to "text", "channel" to "text",
            "partial" to false, "createdAtEstimated" to false, "imported" to false))
        for (name in listOf("communicationChannel", "channel")) {
            val other = if (name == "channel") "communicationChannel" else "channel"
            assertTrue(read(name to "in_person", other to "text").isEmpty())
            assertTrue(read(other to "text", name to "in_person").isEmpty())
            assertTrue(read(name to "unknown").isEmpty())
        }
        for (name in listOf("partial", "createdAtEstimated", "imported"))
            assertTrue(read(name to true, "channel" to "text").isEmpty())
    }

    @Test fun upgradingSkipsOnlyUnverifiedThreadCandidatesFromAnOldCloudBatch() {
        assertTrue(inbox.enable(true, true, now))
        assertTrue(inbox.acceptCursor(owner, before))
        fun oldRow(item: Arrival) = JSONArray().put(item.kind).put(item.room).put(item.sender)
            .put(item.at).put(item.fingerprint).put(item.bubbles)
        val old = JSONArray().put(oldRow(direct.copy(id = "proactive:old"))).put(oldRow(group))
        app.getSharedPreferences("device-inbox-v1", 0).edit().putString("pending", old.toString()).apply()
        assertEquals(group.fingerprint, inbox.pending().single().fingerprint)
        val snapshot = inbox.checkpoint()!!
        assertEquals(before, snapshot.cursor)
        inbox.finish(snapshot, ReadBatch(after, inbox.pending() + direct, more = true), now)
        assertEquals(setOf(group.fingerprint, direct.fingerprint), inbox.pending().map { it.fingerprint }.toSet())
    }

    @Test fun feedUsesPinnedIdentityAndRejectsUnexpectedVersionsSizesAndHashes() {
        val current = InstalledVersion("com.projectsnow.mobile", 6, "a".repeat(64))
        val raw = JSONObject().put("package", current.product).put("version", "2.0.0").put("code", 7)
            .put("signer_sha256", current.certificate).put("apk_bytes", 100L).put("sha256", "b".repeat(64))
            .put("debuggable", false).put("url", "https://other.invalid/file")
        assertEquals("Xiaoji-2.0.0-7.apk", UpdateInfo.parse(raw, current)!!.fileName)
        for ((key, bad) in mapOf("package" to "wrong", "code" to -7, "apk_bytes" to UpdateInfo.MAX + 1,
            "version" to "../../bad", "sha256" to "", "debuggable" to true, "signer_sha256" to "c".repeat(64))) {
            assertTrue(key, runCatching { UpdateInfo.parse(JSONObject(raw.toString()).put(key, bad), current) }.isFailure)
        }
        assertNull(UpdateInfo.parse(raw.put("code", 6), current))
    }

    private fun page(
        number: Int, more: Boolean, id: String = "", stream: String = "thread:char1",
        stamp: Long = now, clear: String = "", originId: String = origin, padding: Int = 0
    ): ByteArray {
        val row = JSONObject().put("id", "m:$id").put("data", JSONObject().put("id",id)
            .put("characterId","char1").put("role","assistant").put("status","sent")
            .put("createdAt",stamp).put("contentBlocks",JSONArray().put(JSONObject())))
        val block = JSONObject().put("stream_id",stream).put("origin",originId).put("records",JSONArray().put(row))
        return JSONObject().put("cursor","adaf36523d14.$number").put("more",more).put("padding"," ".repeat(padding))
            .put("blocks",if (id.isEmpty()) JSONArray() else JSONArray().put(block))
            .put("clears",if (clear.isEmpty()) JSONArray() else JSONArray().put(JSONObject()
                .put("stream_id",clear).put("cleared_ms",stamp)))
            .toString().toByteArray()
    }

    @Test fun twelveCompressedPagesIncludingClearsReachTheTailAndDeliverOnlyOnce() {
        inbox.enable(true,true,now - 1)
        inbox.acceptCursor(owner,before)
        val start = inbox.checkpoint()!!
        var read = 0
        val batch = RecordAlerts.collect(start.cursor,session,emptyList(),{true},{inbox.eligible(it,now + 20)}) { from ->
            assertEquals("adaf36523d14." + (7 + read), from)
            read++
            val clear = if (read == 5) "thread:char1" else ""
            page(7 + read,read != 12, if (read == 5) "" else "item-$read", stamp = now + read,clear=clear,padding=750578)
        }
        assertEquals(12, read)
        assertFalse(batch.more)
        assertEquals("item-12",batch.messages.first().id)
        inbox.finish(start,batch,now+20)
        assertEquals(1,notices.activeNotifications.size)
        assertEquals(now + 12,notices.activeNotifications.single().notification.`when`)
        assertEquals("adaf36523d14.19",inbox.checkpoint()!!.cursor)
        assertTrue(inbox.pending().isEmpty())
        inbox.finish(start,batch,now+20)
        assertEquals(1,notices.activeNotifications.size)
    }

    @Test fun aBudgetBoundaryAndMidScanFailureResumeWithoutPostingStaleCandidates() {
        inbox.enable(true,true,now-1)
        inbox.acceptCursor(owner,before)
        val first = inbox.checkpoint()!!
        var count = 0
        val left = RecordAlerts.collect(first.cursor,session,emptyList(),{true},{it}) { from ->
            count++
            page(from.substringAfter('.').toInt()+1,true,if (count==1) "temporary" else "")
        }
        assertTrue(left.more)
        assertEquals(RecordAlerts.PAGE_LIMIT,count)
        inbox.finish(first,left,now)
        assertTrue(notices.activeNotifications.isEmpty())
        assertEquals(30000L,inbox.due - now)
        val second = PhoneInbox(app).checkpoint()!!
        assertEquals(left.cursor,second.cursor)
        val saved = PhoneInbox(app).pending()
        assertEquals("receipt",saved.single().id)
        assertEquals(left.messages.single().fingerprint,saved.single().fingerprint)
        val partial = RecordAlerts.collect(second.cursor,session,saved,{true},{it}) { from ->
            if (from == second.cursor) page(24,true,clear="thread:char1") else throw java.io.IOException()
        }
        assertTrue(partial.retry)
        inbox.finish(second,partial,now+50)
        assertEquals(120000L,inbox.due - now - 50)
        assertEquals("adaf36523d14.24",inbox.checkpoint()!!.cursor)
        assertTrue(inbox.pending().isEmpty())
        assertTrue(notices.activeNotifications.isEmpty())
        val last = inbox.checkpoint()!!
        val done = RecordAlerts.collect(last.cursor,session,inbox.pending(),{true},{it}) {
            page(25,false,"tail",stamp=now+100)
        }
        inbox.finish(last,done,now+100)
        assertEquals(1,notices.activeNotifications.size)
        assertEquals("adaf36523d14.25",inbox.checkpoint()!!.cursor)
    }

    @Test fun noProgressResetsClearsAndConsentChangesNeverLeakIntermediateAlerts() {
        val first = RecordAlerts.read(page(8,true,"old").inputStream(),before,session)
        val cleared = RecordAlerts.read(page(9,false,"old",clear="thread:char1").inputStream(),first.cursor,session,first.messages)
        assertTrue(cleared.messages.isEmpty())
        val own = RecordAlerts.read(page(9,false,"old",originId=session).inputStream(),first.cursor,session,first.messages)
        assertTrue(own.messages.isEmpty())
        assertTrue(runCatching { RecordAlerts.collect(before,session,emptyList(),{true},{it}) { page(7,true) } }.isFailure)
        var alive = true
        assertTrue(runCatching { RecordAlerts.collect(before,session,emptyList(),{alive},{it}) {
            alive = false
            page(8,true,"stale")
        } }.isFailure)
        var elapsed = 0L
        val timed = RecordAlerts.collect(before,session,emptyList(),{true},{it},{elapsed}) {
            elapsed = 60001L
            page(8,true,"carried")
        }
        assertTrue(timed.more)
        assertEquals("adaf36523d14.8",timed.cursor)
    }
}
