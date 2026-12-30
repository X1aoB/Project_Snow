package com.projectsnow.mobile

import android.Manifest
import android.app.Application
import android.app.NotificationManager
import android.app.Service
import android.app.job.JobScheduler
import android.content.Intent
import android.os.Looper
import android.webkit.CookieManager
import java.time.Instant
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35, 36, 37])
@ConscryptMode(ConscryptMode.Mode.OFF)
class AccountMailTest {
    private val app get() = RuntimeEnvironment.getApplication() as Application
    private val mail get() = AccountLetterSchedule(app)
    private val inbox get() = PhoneInbox(app)
    private val jobs get() = app.getSystemService(JobScheduler::class.java)
    private val manager get() = app.getSystemService(NotificationManager::class.java)
    private val cards get() = manager.activeNotifications.filter { it.id == PhoneInbox.NOTICE }
    private val owner = "b".repeat(64)
    private val now = System.currentTimeMillis()
    private val expires = now + 3 * 86400000L
    private val request = UUID.randomUUID().toString()
    private val event = UUID.randomUUID().toString()
    private val permit = LetterPermit(expires, QuietTime(enabled = false))
    private fun consent(on: Boolean = true) = JSONObject().put("v", 1).put("owner", owner)
        .put("enabled", on).put("expiresAt", if (on) expires else 0L)
    private fun login(value: String) {
        val cookies = CookieManager.getInstance()
        cookies.removeAllCookies(null)
        cookies.setCookie(Portal.SITE + "/", "__Host-snow_session=sns1_" + value.repeat(43) + "; Path=/; Secure")
    }
    private fun item(seq: Int = 1) = JSONObject().put("seq", seq).put("event_id", event).put("request_id", request)
        .put("message_id", "proactive:$request").put("character_id", "char1").put("created_ms", now)
        .put("source", "letter").put("status", "completed").put("content_blocks", JSONArray()
            .put(JSONObject().put("type", "message").put("text", "synthetic-content"))
            .put(JSONObject().put("type", "sticker"))).put("usage", JSONObject().put("model", "private-fixture"))
    private fun page(vararg items: JSONObject, after: Long = 0L, more: Boolean = false) = AccountMail.read(
        JSONObject().put("items", JSONArray(items.toList())).put("more", more).toString().byteInputStream(), after)

    @Before fun before() {
        MessageJob.visible = false
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        inbox.clear()
        login("a")
        assertTrue(inbox.scope(JSONObject().put("owner", owner).put("actors", JSONArray("""[["char1","角色"]]"""))
            .put("enabled", false).put("quiet", JSONObject().put("enabled", false))))
        assertTrue(inbox.enable(true, now = now - 10000))
    }
    @After fun after() { inbox.clear(); MessageJob.visible = false }

    private fun approved(): MailScope {
        assertTrue(BackgroundStatus(app).enable())
        assertTrue(mail.confirm(consent(), now))
        return mail.checkpoint()!!
    }

    @Test fun explicitAccountOnlySessionIsBoundedAndLeavesTheOrdinaryJobAndGrantAlone() {
        val snapshot = approved()
        mail.finish(snapshot, permit, page(), now)
        assertFalse(inbox.cloud)
        assertFalse(LetterSchedule(app).enabled)
        assertFalse(InboxSession.start(app))
        MessageJob.visible = true
        assertFalse(InboxSession.start(app, includeAccount = false))
        assertTrue(InboxSession.start(app))
        val intent = shadowOf(app).nextStartedService!!
        assertNull(intent.extras)
        assertEquals(snapshot.generation, intent.identifier)
        val control = Robolectric.buildService(InboxSession::class.java).create()
        val clock = shadowOf(Looper.getMainLooper())
        try {
            val service = control.get()
            assertEquals(Service.START_NOT_STICKY, service.onStartCommand(intent, 0, 1))
            assertTrue(InboxSession.accelerating(snapshot.generation))
            assertEquals(now + 300000L, mail.deadline(true, now))
            assertEquals(now + 900000L, mail.deadline(false, now))
            clock.idleFor(149, TimeUnit.MINUTES)
            assertTrue(InboxSession.start(app))
            assertTrue(InboxSession.accelerating(snapshot.generation))
            clock.idleFor(1, TimeUnit.MINUTES)
            assertEquals("系统调度", InboxSession.state(app))
            assertFalse(InboxSession.accelerating(snapshot.generation))
            assertNotNull(jobs.getPendingJob(AccountLetterSchedule.ID))
            assertEquals(snapshot, mail.checkpoint())
            assertFalse(LetterSchedule(app).enabled)
        } finally { control.destroy() }
    }

    @Test fun revokingTheOnlyPurposeStopsTheServiceAndReapprovalCannotRestartIt() {
        val snapshot = approved()
        MessageJob.visible = true
        assertTrue(InboxSession.start(app))
        val intent = shadowOf(app).nextStartedService!!
        val control = Robolectric.buildService(InboxSession::class.java).create()
        try {
            control.get().onStartCommand(intent, 0, 1)
            assertTrue(InboxSession.accelerating(snapshot.generation))
            assertTrue(mail.confirm(consent(false)))
            assertTrue(mail.confirm(consent()))
            shadowOf(Looper.getMainLooper()).idle()
            assertEquals("系统调度", InboxSession.state(app))
            assertNotEquals(snapshot.generation, mail.checkpoint()!!.generation)
            assertNull(shadowOf(app).nextStartedService)
        } finally { control.destroy() }
    }

    private inner class Source(val batch: LetterBatch = page(item())) : AccountMailSource {
        val calls = mutableListOf<String>()
        val sessionId = UUID.randomUUID().toString()
        var permitAfterRead: LetterPermit? = permit
        var failure: Exception? = null
        val entered = CountDownLatch(1)
        val proceed = CountDownLatch(1)
        val stopped = CountDownLatch(1)
        override fun mailSession(cookie: String, owner: String): String {
            require(PhoneRequest.session(cookie) != null && owner == this@AccountMailTest.owner)
            calls.add("account")
            return sessionId
        }
        override fun background(cookie: String, session: String): LetterPermit? {
            calls.add("permission")
            return if (entered.count > 0) permit else permitAfterRead
        }
        override fun letters(cookie: String, session: String, after: Long): LetterBatch {
            calls.add("after=$after")
            entered.countDown()
            check(proceed.await(10, TimeUnit.SECONDS))
            failure?.let { throw it }
            return batch
        }
        override fun stop() = stopped.countDown()
    }

    private fun drain() {
        val end = System.nanoTime() + 10_000_000_000L
        while (AccountLetterRead.running && System.nanoTime() < end) {
            shadowOf(Looper.getMainLooper()).idle()
            if (AccountLetterRead.running) Thread.sleep(5)
        }
        assertFalse(AccountLetterRead.running)
    }

    private fun using(source: Source, run: (AccountLetterRead, AccountLetterRead) -> Unit) {
        val first = AccountLetterRead(app) { source }
        val second = AccountLetterRead(app) { source }
        try { run(first, second) } finally {
            source.proceed.countDown()
            first.close()
            second.close()
            drain()
        }
    }

    private fun readReceipt(session: String) = JSONObject().put("v", 1).put("owner", owner)
        .put("sessionId", session).put("room", "char1").put("messageId", "proactive:$request")

    @Test fun exactForegroundReadCannotSuppressTheNextLetterInTheSameRoomAtTheSameTime() {
        val snapshot = approved()
        val other = UUID.randomUUID().toString()
        val nextEvent = UUID.randomUUID().toString()
        val next = item(2).put("request_id", other).put("message_id", "proactive:$other").put("event_id", nextEvent)
        val source = Source(page(item(), next))
        MessageJob.visible = true
        repeat(2) { assertTrue(inbox.acknowledgeLetter(readReceipt(source.sessionId), snapshot.session)) }
        assertTrue(cards.isEmpty())
        assertEquals(snapshot, mail.checkpoint())
        val stored = app.getSharedPreferences("device-inbox-v1", 0).getString("letterReads", "")!!
        assertTrue(Regex("[0-9a-f]{64}").matches(stored))
        assertFalse(stored.contains(source.sessionId) || stored.contains(request))
        MessageJob.visible = false
        using(source) { _, job ->
            source.proceed.countDown()
            assertTrue(job.start())
            drain()
            assertEquals(listOf("account", "permission", "after=0", "permission"), source.calls)
            assertEquals(2L, mail.checkpoint()!!.after)
            assertEquals(2, cards.single().notification.number)
            val ticket = tap().getStringExtra("ticket")!!
            assertEquals(Room("thread", "char1", owner, true, nextEvent), inbox.take(ticket))
        }
    }

    @Test fun readingTheOnlyAccountLetterConsumesItWithoutCreatingACardOrAPlan() {
        val snapshot = approved()
        val source = Source()
        MessageJob.visible = true
        assertTrue(inbox.acknowledgeLetter(readReceipt(source.sessionId), snapshot.session))
        MessageJob.visible = false
        using(source) { session, _ ->
            source.proceed.countDown()
            assertTrue(session.start(snapshot.generation))
            drain()
            assertEquals(1L, mail.checkpoint()!!.after)
            assertTrue(cards.isEmpty())
            assertFalse(LetterSchedule(app).enabled)
        }
    }

    @Test fun onlyTheConfirmedLoginSessionAndExactRoomCanMatchAnAcknowledgement() {
        val snapshot = approved()
        val source = Source()
        val args = readReceipt(source.sessionId)
        assertFalse(inbox.acknowledgeLetter(args, snapshot.session))
        MessageJob.visible = true
        assertFalse(inbox.acknowledgeLetter(args, null))
        for ((name, bad) in mapOf("owner" to "a".repeat(64), "sessionId" to "bad", "room" to "bad/path",
            "messageId" to request, "eventId" to event)) {
            assertFalse(inbox.acknowledgeLetter(readReceipt(source.sessionId).put(name, bad), snapshot.session))
        }
        login("b")
        assertFalse(inbox.acknowledgeLetter(args, snapshot.session))
        login("a")
        assertTrue(inbox.acknowledgeLetter(readReceipt(UUID.randomUUID().toString()), snapshot.session))
        assertTrue(inbox.acknowledgeLetter(args.put("room", "char2"), snapshot.session))
        MessageJob.visible = false
        using(source) { _, job ->
            source.proceed.countDown()
            assertTrue(job.start())
            drain()
            assertEquals(1L, mail.checkpoint()!!.after)
            assertEquals(Room("thread", "char1", owner, true, event), inbox.take(tap().getStringExtra("ticket")!!))
        }
    }

    @Test fun competingJobAndSessionReadOnlyOnePageAndCommitOnce() {
        val snapshot = approved()
        val source = Source()
        using(source) { session, job ->
            assertFalse(session.start("stale"))
            assertTrue(session.start(snapshot.generation))
            assertTrue(source.entered.await(10, TimeUnit.SECONDS))
            assertFalse(job.start())
            job.cancel() // The competing OS callback cannot cancel the session.
            source.proceed.countDown()
            drain()
            assertEquals(listOf("account", "permission", "after=0", "permission"), source.calls)
            assertEquals(1, cards.size)
            assertEquals(1L, mail.checkpoint()!!.after)
            assertFalse(job.start())
            assertFalse(session.start(snapshot.generation))
            assertTrue(mail.description().contains("上次检查"))
            assertFalse(LetterSchedule(app).enabled)
        }
    }

    @Test fun evenAStoppingJobKeepsTheReadSlotUntilItsConnectionReturns() {
        val snapshot = approved()
        val source = Source()
        using(source) { job, session ->
            var completed = false
            assertTrue(job.start { completed = true })
            assertTrue(source.entered.await(10, TimeUnit.SECONDS))
            job.cancel()
            assertTrue(source.stopped.await(10, TimeUnit.SECONDS))
            assertFalse(session.start(snapshot.generation))
            source.proceed.countDown()
            drain()
            assertFalse(completed)
            assertEquals(snapshot, mail.checkpoint())
            assertTrue(cards.isEmpty())
        }
    }

    @Test fun remoteRevocationDuringAnInboxReadRetiresTheGrantWithoutDelivery() {
        val snapshot = approved()
        val source = Source().apply { permitAfterRead = null }
        using(source) { session, _ ->
            source.proceed.countDown()
            assertTrue(session.start(snapshot.generation))
            drain()
            assertFalse(mail.enabled)
            assertTrue(cards.isEmpty())
            assertNull(jobs.getPendingJob(AccountLetterSchedule.ID))
        }
    }

    @Test fun localReapprovalWithTheSameExpiryDoesNotAdoptAnInFlightRead() {
        val snapshot = approved()
        val source = Source()
        using(source) { session, _ ->
            assertTrue(session.start(snapshot.generation))
            assertTrue(source.entered.await(10, TimeUnit.SECONDS))
            assertTrue(mail.confirm(consent(false)))
            assertTrue(mail.confirm(consent()))
            source.proceed.countDown()
            drain()
            assertTrue(cards.isEmpty())
            assertEquals(0L, mail.checkpoint()!!.after)
            assertNotEquals(snapshot.generation, mail.checkpoint()!!.generation)
        }
    }

    @Test fun failedReadsKeepTheCursorAndShareExponentialBackoffAcrossBothCallers() {
        val snapshot = approved()
        val source = Source().apply { failure = StatusFailure(503) }
        using(source) { session, job ->
            source.proceed.countDown()
            assertTrue(session.start(snapshot.generation))
            drain()
            val retry = mail.due
            assertTrue(retry >= now + 120000L)
            assertEquals(retry, mail.deadline(true, now))
            assertFalse(job.start())
            assertFalse(session.start(snapshot.generation))
            assertTrue(mail.description().contains("等待重试"))
            mail.defer(snapshot, systemJob = true, now = retry)
            assertEquals(retry + 240000L, mail.deadline(true, retry))
            assertEquals(snapshot, mail.checkpoint())
            assertTrue(cards.isEmpty())
            assertFalse(LetterSchedule(app).enabled)
        }
    }

    private fun tap() = shadowOf(cards.single().notification.contentIntent).savedIntent

    private fun cloudEnabled() {
        assertTrue(inbox.scope(JSONObject().put("owner", owner).put("actors", JSONArray("""[["char1","角色"]]"""))
            .put("enabled", true).put("quiet", JSONObject().put("enabled", false))))
        assertTrue(inbox.enable(true, true, now))
        assertTrue(inbox.acceptCursor(owner, "adaf36523d14.7"))
    }

    private fun cloudCopy() {
        val key = "proactive:$request"
        val data = JSONObject().put("id", key).put("source", "letter").put("characterId", "char1")
            .put("role", "assistant").put("status", "sent").put("createdAt", now)
            .put("contentBlocks", JSONArray().put(JSONObject().put("type", "message")))
        val block = JSONObject().put("stream_id", "thread:char1").put("origin", UUID.randomUUID().toString())
            .put("records", JSONArray().put(JSONObject().put("id", "m:$key").put("data", data)))
        val body = JSONObject().put("cursor", "adaf36523d14.8").put("blocks", JSONArray().put(block))
        val snapshot = inbox.checkpoint()!!
        val batch = RecordAlerts.read(body.toString().byteInputStream(), snapshot.cursor, UUID.randomUUID().toString())
        inbox.finish(snapshot, batch, now)
        assertEquals("adaf36523d14.8", inbox.checkpoint()!!.cursor)
    }

    @Test fun cloudFirstCannotConsumeAnAccountReceiptOrItsEventRoute() {
        cloudEnabled()
        val snapshot = approved()
        cloudCopy()
        assertTrue(cards.isEmpty())
        mail.finish(snapshot, permit, page(item()), now)
        assertEquals(1L, mail.checkpoint()!!.after)
        assertEquals(Room("thread", "char1", owner, true, event), inbox.take(tap().getStringExtra("ticket")!!, now))
    }

    @Test fun accountFirstKeepsOneCardAndOneAuthenticatedRouteAfterCloudSync() {
        cloudEnabled()
        val ticket = postLetter()
        cloudCopy()
        assertEquals(ticket, tap().getStringExtra("ticket"))
        assertEquals(2, cards.single().notification.number)
        assertEquals(Room("thread", "char1", owner, true, event), inbox.take(ticket, now))
    }

    @Test fun aRevokedLetterCannotBeRelayedByOrdinaryCloudSync() {
        cloudEnabled()
        val snapshot = approved()
        assertTrue(mail.confirm(consent(false)))
        cloudCopy()
        mail.finish(snapshot, permit, page(item()), now)
        assertNull(mail.checkpoint())
        assertTrue(cards.isEmpty())
    }

    private fun postLetter(): String {
        assertTrue(BackgroundStatus(app).enable())
        assertTrue(mail.confirm(consent(), now))
        mail.finish(mail.checkpoint()!!, permit, page(item()), now)
        val intent = tap()
        assertEquals(setOf("ticket"), intent.extras!!.keySet())
        val ticket = intent.getStringExtra("ticket")!!
        assertEquals(ticket, intent.identifier)
        assertEquals(ticket, Policy.ticket(ticket))
        assertNotEquals(event, ticket)
        assertNotEquals(request, ticket)
        return ticket
    }

    @Test fun accountTapExposesOnlyTheOriginalEventOnceInsideTheSameSession() {
        val ticket = postLetter()
        assertNull(inbox.take(event, now))
        assertEquals(Room("thread", "char1", owner, true, event), inbox.take(ticket, now))
        assertNull(inbox.take(ticket, now))
        assertFalse(app.getSharedPreferences("device-inbox-v1", 0).all.toString().contains(event))
    }

    @Test fun anotherSessionOfTheSameOwnerCannotUseOrReplayAnOldTicket() {
        val ticket = postLetter()
        login("b")
        assertNull(inbox.take(ticket, now))
        login("a")
        assertNull(inbox.take(ticket, now))
    }

    @Test fun revocationRemovesAnOutstandingTicketAndReapprovalCannotRestoreIt() {
        val ticket = postLetter()
        assertTrue(mail.confirm(consent(false)))
        assertTrue(cards.isEmpty())
        assertTrue(mail.confirm(consent(), now))
        assertNull(inbox.take(ticket, now))
    }

    @Test fun tapCannotOutliveTheGrantEvenBeforeTheSystemCardTimesOut() {
        val until = now + 30000L
        assertTrue(BackgroundStatus(app).enable())
        assertTrue(mail.confirm(consent().put("expiresAt", until), now))
        mail.finish(mail.checkpoint()!!, permit.copy(until = until), page(item()), now)
        assertNull(inbox.take(tap().getStringExtra("ticket")!!, until))
    }

    @Test fun laterCloudMessageInSameRoomCannotInheritAnAccountEvent() {
        val ticket = postLetter()
        val other = Arrival("thread", "char1", "char1", "proactive:" + UUID.randomUUID(), now + 1)
        assertTrue(inbox.deliver(other, owner, remote = true, now = now + 1))
        val replacement = tap().getStringExtra("ticket")!!
        assertNull(inbox.take(ticket, now + 1))
        assertTrue(mail.confirm(consent(false)))
        assertEquals(Room("thread", "char1", owner, true), inbox.take(replacement, now + 1))
    }

    @Test fun permissionsAreIndependentAndNoNotificationJobCanStartADeviceLetter() {
        val local = LetterSchedule(app)
        assertNull(mail.checkpoint())
        assertFalse(mail.confirm(consent().put("credential", "ignored")))
        assertFalse(mail.confirm(consent().put("owner", "c".repeat(64))))
        assertTrue(mail.confirm(consent(), now))
        assertNull(mail.checkpoint())
        assertTrue(jobs.allPendingJobs.isEmpty())
        assertTrue(BackgroundStatus(app).enable())
        val job = jobs.getPendingJob(AccountLetterSchedule.ID)!!
        assertTrue(job.isPersisted)
        assertEquals(setOf("at"), job.extras.keySet())
        assertFalse(inbox.cloud)
        assertFalse(local.enabled)
        assertFalse(inbox.synced)
        jobs.cancelAll()
        BackgroundReceiver().onReceive(app, Intent(Intent.ACTION_BOOT_COMPLETED))
        assertNotNull(jobs.getPendingJob(AccountLetterSchedule.ID))
        assertNull(shadowOf(app).nextStartedService)
        assertTrue(mail.confirm(consent(false)))
        assertFalse(mail.enabled)
        assertTrue(jobs.allPendingJobs.isEmpty())
    }

    @Test fun skipNonMetadataPersistCursorAndDeduplicateAllThreeDeliveryPaths() {
        assertTrue(BackgroundStatus(app).enable())
        assertTrue(mail.confirm(consent(), now))
        val snapshot = mail.checkpoint()!!
        val batch = page(item(), more = true)
        val receipt = batch.items.single()
        assertEquals(2, receipt.arrival.bubbles)
        assertEquals(digest(event), receipt.event)
        mail.finish(snapshot, permit, batch, now)
        assertEquals(2, cards.single().notification.number)
        assertEquals(now + 30000L, mail.due)
        assertEquals(mail.due, mail.deadline(true, now))
        assertFalse(inbox.deliver(receipt.arrival, owner, now = now))
        assertTrue(inbox.eligible(listOf(receipt.arrival), now).isEmpty())
        val updated = mail.checkpoint()!!
        assertEquals(1L, updated.after)
        mail.finish(updated, permit, page(item(2), after = 1), now)
        assertEquals(2, cards.single().notification.number)
        assertEquals(2L, mail.checkpoint()!!.after)
        assertEquals(now + MessageJob.INTERVAL, mail.due)
        val storage = app.getSharedPreferences("account-letters-v1", 0).all.toString()
        for (text in listOf("synthetic-content", "private-fixture", event, request, owner, "sns1_"))
            assertFalse(storage.contains(text))
        login("b")
        mail.finish(snapshot, permit, batch, now)
        assertFalse(mail.enabled)
        assertNull(jobs.getPendingJob(AccountLetterSchedule.ID))
    }

    @Test fun blockedOrExpiredReceiptsNeverAlertAndDoNotRenewConsent() {
        assertTrue(BackgroundStatus(app).enable())
        assertTrue(mail.confirm(consent(), now))
        val snapshot = mail.checkpoint()!!
        val silence = QuietTime(start = "22:00", end = "08:00", zone = "UTC")
        val night = Instant.parse("2026-12-15T23:23:45Z").toEpochMilli()
        assertEquals(Instant.parse("2026-12-16T08:00:00Z").toEpochMilli(), silence.resumes(night))
        val inside = Instant.ofEpochMilli(now).atZone(java.time.ZoneId.of("UTC"))
            .toLocalTime().minusMinutes(1).toString().take(5)
        val end = java.time.LocalTime.parse(inside).plusHours(2).toString().take(5)
        val blocked = QuietTime(true, inside, end, "UTC")
        mail.finish(snapshot, permit.copy(hours = blocked), page(item()), now)
        assertTrue(cards.isEmpty())
        assertEquals(0L, mail.checkpoint()!!.after)
        assertEquals(blocked.resumes(now), mail.due)
        assertEquals(mail.due, mail.deadline(true, now))
        assertTrue(mail.description(now).contains("免打扰中"))
        mail.finish(snapshot, permit.copy(until = expires + 1), page(item()), now)
        assertFalse(mail.enabled)
        assertTrue(cards.isEmpty())
        assertTrue(mail.confirm(consent(), now))
        assertNull(mail.checkpoint(expires))
        assertFalse(mail.enabled)
    }

    @Test fun malformedPagesNeverAdvanceAndAccountLoginDoesNotRequireCloud() {
        val sid = UUID.randomUUID().toString()
        val login = JSONObject().put("session_id", sid).put("signed_in", true).put("history_scope", owner)
            .put("records", JSONObject().put("enabled", false))
        fun read() = RecordAlerts.session(login.toString().byteInputStream(), owner, requiresCloud = false)
        assertEquals(sid, read())
        assertNull(RecordAlerts.session(login.toString().byteInputStream(), owner))
        login.put("account", JSONObject().put("purge_after_ms", now))
        assertNull(read())
        val state = JSONObject().put("enabled", true).put("zone", "UTC").put("quiet", "22:00-07:00").put("expires_ms", expires)
        assertEquals("07:00", AccountMail.permission(state.toString().byteInputStream())!!.hours.end)
        assertNull(AccountMail.permission("""{"enabled":false}""".byteInputStream()))
        for (field in listOf("seq", "event_id", "request_id", "message_id", "created_ms", "status", "source")) {
            assertTrue(runCatching { page(item().put(field, "invalid")) }.isFailure)
        }
        assertTrue(runCatching { page(item(2), item(1)) }.isFailure)
        assertTrue(runCatching { page(more = true) }.isFailure)
        assertTrue(runCatching { page(item(), after = 1) }.isFailure)
    }
}
