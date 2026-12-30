package com.projectsnow.mobile

import android.Manifest
import android.app.AlarmManager
import android.app.Application
import android.app.Notification
import android.app.NotificationManager
import android.app.Service
import android.app.job.JobScheduler
import android.content.Intent
import android.content.pm.ServiceInfo
import android.webkit.CookieManager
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
class BackgroundDeliveryTest {
    private val app get() = RuntimeEnvironment.getApplication() as Application
    private val manager get() = app.getSystemService(NotificationManager::class.java)
    private val jobs get() = app.getSystemService(JobScheduler::class.java)
    private val alarms get() = shadowOf(app.getSystemService(AlarmManager::class.java))
    private val status get() = BackgroundStatus(app)
    private val inbox get() = PhoneInbox(app)
    private val letters get() = LetterSchedule(app)
    private val scope get() = InvitationClock(app).scope()!!
    private val owner = "c".repeat(64)
    private val now = System.currentTimeMillis()
    private val plan = LetterPlan("90bb005f-06f7-478b-8548-c2f663f8f77a", now + 60000)
    private val next = LetterPlan("0dacf26d-992a-419a-aa44-97e90a1a449a", now + 120000)
    private fun account(id: String = owner, quiet: Boolean = false) = JSONObject().put("owner", id)
        .put("actors", JSONArray("""[["a","角色"]]""")).put("enabled", false)
        .put("quiet", JSONObject().put("enabled", quiet).put("start","00:00").put("end","23:59").put("timeZone","UTC"))

    private fun login(letter: String) {
        val manager = CookieManager.getInstance()
        manager.removeAllCookies(null)
        manager.setCookie(Portal.SITE + "/", "__Host-snow_session=sns1_" + letter.repeat(43) + "; Path=/; Secure")
    }

    @Before fun setup() {
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        MessageJob.visible = false
        login("A")
        inbox.clear()
        inbox.scope(account())
        assertTrue(inbox.enable(true, now = now))
    }

    @After fun stop() {
        MessageJob.visible = false
        inbox.clear()
    }

    @Test fun independentAccessExplainsLegacyMissingExpiredAndRevokedStatesWithoutPersistingAnyGrant() {
        fun event() = JSONObject().put("v",1).put("planId",plan.id).put("at",plan.at)
        val unknown = LetterAccess.parse(event())!!
        assertTrue(unknown.permits(plan, now)) // pre-metadata site still verifies its own grant
        assertTrue(unknown.description(plan, now).contains("尚未确认"))
        assertFalse(unknown.permits(null, now))
        val temporary = LetterAccess.parse(event().put("recoverable", false))!!
        assertFalse(temporary.permits(plan, now))
        assertTrue(temporary.description(plan, now).contains("本页"))
        val active = LetterAccess.parse(event().put("recoverable",true).put("expiresAt",now + 7200000)
            .put("reason","ready"))!!
        assertTrue(active.permits(plan, now))
        assertTrue(active.description(plan, now).contains("120 分钟"))
        assertFalse(active.permits(plan, now + 7200000))
        assertTrue(active.description(plan, now + 7200000).contains("已过期"))
        assertFalse(active.copy(expiresAt=plan.at).permits(plan, now))
        assertTrue(active.copy(expiresAt=plan.at).description(plan, now).contains("到期之后"))
        for ((reason, text) in mapOf("login" to "登录", "quota" to "额度不足", "expired" to "已过期",
            "quiet" to "免打扰","disabled" to "她们主动发消息","consent" to "确认授权","session" to "会话",
            "busy" to "处理中","line" to "接通有效线路","unavailable" to "无法确认")) {
            val denied = LetterAccess.parse(event().put("planId","").put("at",0)
                .put("recoverable",false).put("reason",reason).put("expiresAt",0))!!
            assertFalse(denied.permits(plan, now))
            assertTrue(denied.description(null, now).contains(text))
        }
        for (bad in listOf(-1,1.5,"123",true)) assertNull(LetterAccess.parse(event().put("expiresAt",bad)))
        assertNull(LetterAccess.parse(event().put("recoverable",1)))
        assertNull(LetterAccess.parse(event().put("reason","free-text")))
        assertNull(LetterAccess.parse(event().put("extra","ignored")))
        assertFalse(letters.enabled)
    }

    @Test fun notificationPermissionAloneNeverEnablesWorkAndOnlyTheCurrentActionCanStop() {
        assertFalse(status.enabled)
        assertFalse(letters.enable(scope,plan,now))
        assertTrue(status.enable())
        assertFalse(inbox.synced)
        assertFalse(letters.offer(plan,now))
        assertTrue(jobs.allPendingJobs.isEmpty())
        val bar = manager.activeNotifications.single().notification
        assertTrue(bar.flags and Notification.FLAG_ONGOING_EVENT != 0)
        assertEquals(Notification.VISIBILITY_PRIVATE, bar.visibility)
        assertFalse(bar.publicVersion.extras.containsKey(Notification.EXTRA_TEXT))
        val stop = shadowOf(bar.actions.single().actionIntent).savedIntent
        assertNull(stop.extras)
        assertTrue(letters.enable(scope,plan,now))
        assertEquals(setOf("at"), jobs.getPendingJob(LetterSchedule.ID)!!.extras.keySet())
        assertTrue(jobs.getPendingJob(LetterSchedule.ID)!!.isPersisted)
        assertEquals(1, alarms.scheduledAlarms.size)
        BackgroundReceiver().onReceive(app,stop)
        assertFalse(status.enabled)
        assertFalse(letters.enabled)
        assertTrue(inbox.enabled)
        assertTrue(jobs.allPendingJobs.isEmpty())
        assertTrue(alarms.scheduledAlarms.isEmpty())
        assertTrue(manager.activeNotifications.isEmpty())
        assertTrue(status.enable())
        BackgroundReceiver().onReceive(app,stop)
        assertTrue(status.enabled)
    }

    @Test fun reloadBootWithoutPairingKeepsDeadlineButLogoutRevokesIt() {
        assertTrue(status.enable())
        assertTrue(letters.enable(scope,plan,now))
        repeat(4) { assertTrue(letters.offer(plan,now + 20000)) }
        assertEquals(1, jobs.allPendingJobs.size)
        assertEquals(1, alarms.scheduledAlarms.size)
        jobs.cancelAll()
        manager.cancelAll()
        BackgroundReceiver().onReceive(app, Intent(Intent.ACTION_BOOT_COMPLETED))
        assertEquals(plan, letters.next)
        assertTrue(letters.pending)
        assertEquals(1, manager.activeNotifications.size)
        assertNull(shadowOf(app).nextStartedService)
        BackgroundReceiver().onReceive(app, Intent(Intent.ACTION_MY_PACKAGE_REPLACED))
        assertTrue(letters.pending)
        assertTrue(letters.offer(next,now))
        letters.wake(plan.at,plan.at)
        assertEquals(next,letters.next)
        assertEquals(1, alarms.scheduledAlarms.size)
        InvitationClock(app).withdraw()
        assertEquals(next,letters.next)
        // A real logout is still authoritative, irrespective of old site enrollment.
        assertTrue(inbox.scope(account("")))
        BackgroundReceiver().onReceive(app, Intent(Intent.ACTION_BOOT_COMPLETED))
        assertFalse(letters.enabled)
        assertFalse(inbox.enabled)
        assertTrue(manager.activeNotifications.isEmpty())
    }

    @Test fun oneReservationSurvivesReconstructionAndUnknownCannotAuthorizeAnotherCheck() {
        assertTrue(status.enable())
        assertFalse(letters.enable(scope,plan.copy(at = now + 131 * 60000L), now))
        assertFalse(letters.enable(scope,plan.copy(at = now), now))
        assertTrue(letters.enable(scope,plan,now))
        assertFalse(letters.begin(plan,plan.at-1))
        // Focus loss and onPause alone do not authorize a parallel writer.
        MessageJob.visible = true
        assertFalse(letters.begin(plan,plan.at))
        MessageJob.visible = false
        assertTrue(letters.begin(plan,plan.at))
        assertFalse(LetterSchedule(app).begin(plan,plan.at))
        assertTrue(letters.lastState!!.contains("中断"))
        assertFalse(letters.offer(next,plan.at))
        assertFalse(letters.enabled)
        assertFalse(letters.enable(scope,plan.copy(at=plan.at+60000L),plan.at))
        assertTrue(letters.enable(scope,next,plan.at))
        letters.complete(plan,"unknown")
        assertEquals(next,letters.next)
        letters.complete(plan,"delivered")
        assertEquals(next,letters.next)
        assertEquals(1,manager.activeNotifications.size)
        assertTrue(letters.begin(next,next.at+LetterPlan.LATE))
        letters.complete(next,"skipped")
        assertNull(letters.next)
        assertFalse(letters.offer(next, next.at))
    }

    @Test fun onlyAFreshDeviceConfirmationCanCrossTheOldHorizonAndOnlyOnItsOwnLine() {
        val far = plan.copy(at = now + 9 * 3600000L)
        val alias = "20b3511a-5db3-4217-afb7-2e079a021cd4"
        val access = LetterAccess(true, now + 12 * 3600000L, "ready", alias)
        assertTrue(status.enable())
        assertFalse(letters.enable(scope, far, now))
        assertTrue(letters.enable(scope, far, now, access))
        assertTrue(letters.pending)
        assertTrue(letters.local)
        assertTrue(letters.matches(access))
        assertFalse(letters.matches(access.copy(expiresAt = access.expiresAt + 1)))
        assertFalse(letters.matches(access.copy(localGrant = null)))
        assertFalse(letters.matches(access.copy(localGrant = plan.id)))
        assertFalse(letters.repairOnly(far, far.at + LetterPlan.LATE))
        assertTrue(letters.repairOnly(far, far.at + LetterPlan.LATE + 1))
        assertTrue(letters.restore(far.at + LetterPlan.LATE + 1))
        assertFalse(letters.restore(access.expiresAt))
        assertFalse(letters.enabled)
        assertFalse(letters.pending)
        assertFalse(letters.enable(scope, far.copy(at = access.expiresAt), now, access))
    }

    @Test fun deviceFeeDecisionWorksWithoutNotificationsAndDoesNotGrantAnyNotificationPermission() {
        assertTrue(inbox.enable(false))
        shadowOf(app).denyPermissions(Manifest.permission.POST_NOTIFICATIONS)
        val access = LetterAccess(true, now + 30L * 86400000, "ready", "20b3511a-5db3-4217-afb7-2e079a021cd4")
        assertFalse(letters.enable(scope, plan, now, access))
        assertFalse(letters.enable(scope, plan, now, access.copy(localGrant = null), separate = true))
        assertTrue(letters.enable(scope, plan, now, access, separate = true))
        assertTrue(letters.independent && letters.pending)
        assertFalse(inbox.enabled || status.enabled || inbox.allowed())
        assertTrue(letters.validScope(plan.at))
        assertTrue(letters.eligible(plan,plan.at))
        assertFalse(letters.enable(scope, plan, now, access, separate = true))
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        assertTrue(inbox.enable(true))
        assertTrue(status.enable())
        status.stop()
        assertTrue(letters.independent && letters.pending)
        assertTrue(inbox.enable(false))
        assertTrue(letters.independent && letters.pending)
        assertTrue(letters.restore(plan.at))
        assertTrue(letters.begin(plan,plan.at))
        letters.complete(plan,"unknown")
        assertFalse(letters.enabled || letters.pending)
        assertTrue(letters.reserved(plan.id))
        assertFalse(letters.enable(scope, plan, now, access, separate = true))
    }

    @Test fun onlyTheFreshFeeAnswerForTheApprovedPlanAndSessionCanEnableLocalMail() {
        assertTrue(inbox.enable(false))
        val view = android.webkit.WebView(app)
        try {
            view.loadUrl(Policy.ORIGIN + "/")
            val page = LetterPage(view)
            page.confirmScope()
            MessageJob.visible = true
            assertTrue(page.receive("phoneLetterReady",JSONObject().put("v",1)))
            val alias = "20b3511a-5db3-4217-afb7-2e079a021cd4"
            fun request(): JSONObject {
                page.askLocal { fail("unexpected fallback") }
                val nonce = shadowOf(view).lastEvaluatedJavascript.substringAfterLast("','").substringBefore("'")
                return JSONObject().put("v",1).put("status","approved").put("nonce",nonce)
                    .put("localGrant",alias).put("planId",plan.id).put("at",plan.at)
            }
            val rejected = request()
            val event = JSONObject().put("v",1).put("planId",plan.id).put("at",plan.at)
                .put("recoverable",true).put("reason","ready").put("expiresAt",now + 86400000L)
                .put("localGrant",next.id)
            assertTrue(page.receive("phoneLetterPlan",event))
            assertFalse(letters.enabled)
            assertEquals("unavailable",page.acceptLocal(rejected))
            assertNull(page.acceptLocal(rejected))
            val accepted = request()
            assertTrue(page.receive("phoneLetterPlan",event.put("localGrant",alias)))
            assertNull(page.acceptLocal(rejected))
            assertFalse(letters.enabled)
            assertEquals("approved",page.acceptLocal(accepted))
            assertTrue(letters.independent && letters.pending)
            letters.disable()
            assertNull(page.acceptLocal(accepted))
            assertEquals("unavailable",page.acceptLocal(request()))
            val stale = request()
            login("B")
            assertEquals("unavailable",page.acceptLocal(stale))
            assertFalse(letters.enabled)
        } finally { view.destroy() }
    }

    @Test fun networkWithdrawalOnlyRetainsAnUnreservedDevicePlan() {
        val due = plan.copy(at = now - 1000)
        val access = LetterAccess(true, now + 3600000, "ready", "20b3511a-5db3-4217-afb7-2e079a021cd4")
        assertTrue(status.enable())
        assertTrue(letters.enable(scope, due, now - 2000, access))
        val boot = LetterRun(app) { fail("stopped jobs have no completion callback") }
        assertTrue(boot.start(due.at))
        assertTrue(boot.deferForNetwork())
        assertFalse(boot.deferForNetwork())
        assertEquals(due, letters.next)
        assertFalse(letters.reserved(due.id))
        val view = android.webkit.WebView(app)
        val page = LetterPage.attach(view)
        val run = LetterRun(app) { fail("stopped jobs have no completion callback") }
        try {
            view.loadUrl(Policy.ORIGIN + "/")
            page.confirmScope()
            assertTrue(page.receive("phoneLetterPlan", JSONObject().put("v", 1).put("planId", due.id)
                .put("at", due.at).put("expiresAt", access.expiresAt).put("reason", "ready")
                .put("recoverable", true).put("localGrant", access.localGrant)))
            assertTrue(page.receive("phoneLetterReady", JSONObject().put("v", 1)))
            assertTrue(run.start(due.at))
            shadowOf(android.os.Looper.getMainLooper()).idle()
            assertTrue(letters.reserved(due.id))
            assertFalse(run.deferForNetwork())
            run.stop()
            assertFalse(letters.enabled)
        } finally {
            run.stop()
            LetterPage.detach(page)
            view.destroy()
        }
    }

    @Test fun localAndLegacyGrantsCannotReplaceEachOtherWithoutUserAction() {
        val view = android.webkit.WebView(app)
        try {
            view.loadUrl(Policy.ORIGIN + "/")
            val page = LetterPage(view)
            page.confirmScope()
            assertTrue(status.enable())
            assertTrue(letters.enable(scope, plan, now))
            val event = JSONObject().put("v",1).put("planId",plan.id).put("at",plan.at)
                .put("recoverable",true).put("reason","ready").put("expiresAt",now + 86400000L)
                .put("localGrant","20b3511a-5db3-4217-afb7-2e079a021cd4")
            assertTrue(page.receive("phoneLetterPlan", event))
            assertFalse(letters.enabled)
            assertTrue(letters.enable(scope, plan, now, page.access))
            assertTrue(page.receive("phoneLetterPlan", event))
            assertTrue(letters.pending)
            assertFalse(page.receive("phoneLetterPlan", event.put("localGrant", "not-a-grant")))
            assertTrue(page.receive("phoneLetterPlan", event.put("localGrant", next.id)))
            assertFalse(letters.enabled)
            assertNull(letters.next)
        } finally { view.destroy() }
    }

    @Test fun consecutiveJobsKeepTheSecondScheduleAndIgnoreAStaleReceipt() {
        assertTrue(status.enable())
        val view = android.webkit.WebView(app)
        val page = LetterPage.attach(view)
        view.loadUrl(Policy.ORIGIN + "/")
        val due = plan.copy(at = now - 1)
        assertTrue(letters.enable(scope,due,now - 10000))
        val run = LetterRun(app) {}
        try {
            assertTrue(run.start(due.at))
            shadowOf(android.os.Looper.getMainLooper()).idle()
            page.confirmScope()
            assertTrue(LetterRun.uses(page))
            assertTrue(page.receive("phoneLetterReady",JSONObject().put("v",1)))
            assertNull(letters.next)
            assertTrue(letters.offer(next,now))
            assertFalse(LetterRun.result(page,next,"skipped"))
            assertTrue(LetterRun.result(page,due,"skipped"))
            assertTrue(letters.pending)
            assertEquals(next,letters.next)
            assertFalse(LetterRun.result(page,due,"unknown"))
            assertEquals(next,letters.next)
        } finally {
            run.stop()
            LetterPage.detach(page)
            view.destroy()
        }
    }

    @Test fun denialQuietExpiryRevocationAndNewSessionFailClosed() {
        assertTrue(status.enable())
        assertTrue(letters.enable(scope,plan,now))
        assertFalse(letters.begin(plan, plan.at + LetterPlan.LATE + 1))
        shadowOf(app).denyPermissions(Manifest.permission.POST_NOTIFICATIONS)
        assertFalse(letters.restore(now))
        assertFalse(letters.pending)
        assertFalse(letters.begin(plan,plan.at))
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        assertTrue(letters.restore(now))
        assertTrue(letters.pending)
        val at = java.time.Instant.parse("2026-12-17T03:00:00Z").toEpochMilli()
        inbox.scope(account(quiet=true))
        assertFalse(letters.eligible(plan.copy(at=at),at))
        inbox.scope(account())
        login("B")
        assertFalse(letters.begin(plan,plan.at))
        assertFalse(letters.restore(now))
        assertFalse(letters.enabled)
        inbox.scope(account("d".repeat(64)))
        assertTrue(jobs.allPendingJobs.isEmpty())
        assertFalse(status.enabled)
        assertFalse(inbox.enabled)
    }

    @Test fun interruptedOrRevokedLetterDoesNotReappearAsANewForegroundAlert() {
        val view = android.webkit.WebView(app)
        try {
            val page = LetterPage(view)
            val event = JSONObject().put("kind","thread").put("letterPlanId",plan.id)
            assertTrue(status.enable())
            assertTrue(letters.enable(scope,plan,now))
            assertTrue(letters.begin(plan,plan.at))
            assertFalse(page.acceptsMessage(event))
            status.stop()
            assertFalse(page.acceptsMessage(event))
            assertFalse(page.acceptsMessage(event.put("letterPlanId","bad-id")))
            assertTrue(page.acceptsMessage(event.put("letterPlanId",next.id)))
            event.remove("letterPlanId")
            assertTrue(page.acceptsMessage(event))
            assertFalse(LetterPage(view, cold = true).acceptsMessage(event))
        } finally { view.destroy() }
    }

    @Test fun releasedWriterOnlyAcceptsTheConfirmedSuccessorUntilReturn() {
        for (state in listOf("delivered","skipped","busy","expired","unknown","unavailable")) {
            val lease = LetterHandoff()
            assertFalse(lease.release(scope,plan))
            assertTrue(lease.request(scope,plan))
            assertFalse(lease.permits(scope,plan))
            assertFalse(lease.release("wrong",plan))
            assertFalse(lease.release(scope,next))
            assertTrue(lease.release(scope,plan))
            assertFalse(lease.release(scope,plan))
            assertFalse(lease.permits(scope,next))
            lease.advance(scope,next,plan,"delivered") // stale result
            assertTrue(lease.permits(scope,plan))
            lease.advance(scope,plan,next,state)
            assertFalse(lease.permits(scope,plan))
            assertFalse(lease.permits("other",next))
            assertEquals(state in setOf("delivered","skipped"),lease.permits(scope,next))
            lease.clear()
            assertFalse(lease.permits(scope,next))
            assertFalse(lease.release(scope,plan))
            assertFalse(lease.request(scope,LetterPlan("",0)))
        }
    }

    @Test fun serviceOnlyFromAVisibleUserWithWorkAndTimeoutRetainsTheSystemJob() {
        assertTrue(status.enable())
        assertFalse(InboxSession.start(app))
        MessageJob.visible = true
        assertFalse(InboxSession.start(app))
        assertTrue(letters.enable(scope,plan,now))
        assertTrue(InboxSession.start(app))
        val intent = shadowOf(app).nextStartedService!!
        val control = Robolectric.buildService(InboxSession::class.java).create()
        val service = control.get()
        try {
            assertEquals(Service.START_NOT_STICKY,service.onStartCommand(intent,0,1))
            assertEquals(ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC,service.foregroundServiceType)
            assertTrue(InboxSession.state(app).startsWith("前台收件至"))
            service.onTaskRemoved(Intent(Intent.ACTION_MAIN))
            assertTrue(letters.pending)
            service.onTimeout(1,ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
            assertEquals("系统调度",InboxSession.state(app))
            assertTrue(letters.pending)
            assertEquals(plan,letters.next)
            status.stop()
            assertFalse(letters.pending)
            assertTrue(manager.activeNotifications.isEmpty())
        } finally { control.destroy() }
    }

    @Test fun liveConsentChangesWithdrawAJobAndExpiredPermissionCannotSchedule() {
        val view = android.webkit.WebView(app)
        try {
            view.loadUrl(Policy.ORIGIN + "/")
            val page = LetterPage(view)
            page.confirmScope()
            assertTrue(page.receive("phoneLetterReady",JSONObject().put("v",1)))
            assertTrue(status.enable())
            assertTrue(letters.enable(scope,plan,now))
            val event = JSONObject().put("v",1).put("planId",plan.id).put("at",plan.at)
            assertTrue(page.receive("phoneLetterPlan",event))
            assertTrue(letters.pending)
            assertTrue(page.receive("phoneLetterPlan",event.put("recoverable",false).put("reason","session")))
            assertFalse(letters.pending)
            assertNull(letters.next)
            assertTrue(page.receive("phoneLetterPlan",event.put("recoverable",true)
                .put("expiresAt",plan.at+1000).put("reason","ready")))
            assertTrue(letters.pending)
            assertEquals(plan,letters.next)
            assertTrue(page.receive("phoneLetterPlan",event.put("expiresAt",now-1)))
            assertFalse(letters.pending)
            assertNull(letters.next)
            assertTrue(page.receive("phoneLetterPlan",event.put("at",0).put("planId","")
                .put("recoverable",false).put("reason","quota").put("expiresAt",0)))
            assertNull(page.offered)
            assertTrue(page.access.description(page.offered,now).contains("额度不足"))
            page.reset()
            assertEquals(LetterAccess(), page.access)
            assertFalse(page.receive("phoneLetterPlan",event))
        } finally { view.destroy() }
    }

    @Test fun duplicateJobStartsCannotDetachTheSystemStopCallbackFromAnAcceptedRun() {
        val due = plan.copy(at = now-1000)
        assertTrue(status.enable())
        assertTrue(letters.enable(scope,due,now-2000))
        assertEquals("系统调度",InboxSession.state(app))
        val params = org.robolectric.shadow.api.Shadow.newInstanceOf(android.app.job.JobParameters::class.java)
        org.robolectric.util.ReflectionHelpers.setField(params,"extras",
            jobs.getPendingJob(LetterSchedule.ID)!!.extras)
        val view = android.webkit.WebView(app)
        val page = LetterPage.attach(view)
        val controller = Robolectric.buildService(LetterJob::class.java).create()
        val job = controller.get()
        try {
            view.loadUrl(Policy.ORIGIN + "/")
            page.confirmScope()
            assertTrue(page.receive("phoneLetterReady",JSONObject().put("v",1)))
            assertTrue(job.onStartJob(params))
            shadowOf(android.os.Looper.getMainLooper()).idle()
            assertTrue(LetterRun.canDeliver(page,due.id))
            assertTrue(letters.reserved(due.id))
            assertFalse(job.onStartJob(params))
            val stale = org.robolectric.shadow.api.Shadow.newInstanceOf(android.app.job.JobParameters::class.java)
            org.robolectric.util.ReflectionHelpers.setField(stale,"extras",
                android.os.PersistableBundle().apply { putLong(InvitationClock.DUE,due.at-1000) })
            assertFalse(job.onStopJob(stale))
            assertTrue(LetterRun.canDeliver(page,due.id))
            assertFalse(job.onStopJob(params))
            assertFalse(LetterRun.running)
            assertFalse(LetterRun.result(page,due,"delivered"))
            assertFalse(letters.enabled)
            assertFalse(letters.offer(next, now))
            assertTrue(letters.lastState!!.contains("未确认"))
            assertNull(shadowOf(app).nextStartedService)
        } finally {
            LetterRun.cancel()
            controller.destroy()
            LetterPage.detach(page)
            view.destroy()
        }
    }

    @Test fun slowSubmittedCheckHasOneExecutionWindowAndThenRequiresReconciliation() {
        val due = plan.copy(at = now-1000)
        assertTrue(status.enable())
        assertTrue(letters.enable(scope,due,now-2000))
        val view = android.webkit.WebView(app)
        val page = LetterPage.attach(view)
        val clock = shadowOf(android.os.Looper.getMainLooper())
        var done = 0
        val run = LetterRun(app) { done++ }
        try {
            view.loadUrl(Policy.ORIGIN + "/")
            page.confirmScope()
            assertTrue(page.receive("phoneLetterReady",JSONObject().put("v",1)))
            assertTrue(run.start(due.at))
            clock.idle()
            for (step in listOf(85L,95L,59L)) {
                clock.idleFor(step,java.util.concurrent.TimeUnit.SECONDS)
                assertTrue(LetterRun.canDeliver(page,due.id))
                assertEquals(0,done)
                assertFalse(LetterRun(app) {}.start(due.at))
            }
            clock.idleFor(1,java.util.concurrent.TimeUnit.SECONDS)
            assertEquals(1,done)
            assertFalse(LetterRun.running)
            assertFalse(letters.enabled)
            assertFalse(LetterRun.result(page,due,"delivered"))
            assertFalse(letters.enable(scope,plan,now))
            assertTrue(letters.lastState!!.contains("未确认"))
        } finally {
            run.stop()
            LetterPage.detach(page)
            view.destroy()
        }
    }

    @Test fun rejectUnknownEntryAndMalformedPermissionEvents() {
        val entry = "/app.1234.js"
        val root = Policy.ORIGIN
        assertTrue(LetterPage.allows(root + "/", "GET",true,false,entry))
        assertTrue(LetterPage.allows(root + entry, "GET",false,false,entry))
        assertTrue(LetterPage.allows(root + "/public/v2/letters","POST",false,false,entry))
        assertTrue(LetterPage.allows(root + "/public/v1/presence/resolve","POST",false,false,entry))
        for (path in listOf("/public/v2/letters/background", "/public/v2/letters/background/revoke",
            "/public/v1/presence/resolve?new", "/public/v2/account/line")) {
            assertFalse(LetterPage.allows(root + path,"POST",false,false,entry))
        }
        val hosted = root + "/public/v2/letters/hosted"
        assertTrue(LetterPage.allows(hosted,"GET",false,false,entry))
        for (url in listOf(hosted, "$hosted/revoke")) {
            assertFalse(LetterPage.allows(url,"POST",false,false,entry))
            assertFalse(LetterPage.allows(url,"GET",true,false,entry))
            assertFalse(LetterPage.allows(url,"GET",false,true,entry))
        }
        for (url in listOf("$hosted/revoke","$hosted/","$hosted?x", "$hosted#x",
            hosted.replace("hosted","%68osted"), hosted.replace("/hosted","%2Fhosted"))) {
            assertFalse(LetterPage.allows(url,"GET",false,false,entry))
        }
        assertFalse(LetterPage.allows(root + "/public/v2/chat/stream","POST",false,false,entry))
        assertFalse(LetterPage.allows(root + "/public/v2/letters","GET",false,false,entry))
        for (path in listOf("/app.123.js", "/app.1234.js?q=1","/official/","/downloads/android/current.json","/privacy"))
            assertFalse(LetterPage.allows(root + path, "GET",false,false,entry))
        assertFalse(LetterPage.allows(root+".invalid/", "GET",true,false,entry))
        assertFalse(LetterPage.allows(root + "/", "GET",true,true,entry))
        val data = JSONObject().put("v",1).put("planId",plan.id).put("at",plan.at)
        assertEquals(plan,LetterPlan.parse(data))
        assertNull(LetterPlan.parse(data.put("at",0)))
        assertNull(LetterPlan.parse(data.put("at",1.5)))
        assertNull(LetterPlan.parse(data.put("at","2")))
        assertNull(LetterPlan.parse(data.put("at",plan.at).put("planId",plan.id.uppercase())))
        assertTrue(LetterPlan.parse(data.put("at",0).put("planId",""))!!.cancelled)
    }

    @Test fun forceStopWinsOverRemovalAmbiguityAndNormalUpdatesKeepExistingConsent() {
        assertNull(BackgroundStatus.pauseReason(false, false, false))
        assertNull(BackgroundStatus.pauseReason(false, false, true))
        assertTrue(BackgroundStatus.pauseReason(true, false, false)!!.contains("强行停止"))
        assertTrue(BackgroundStatus.pauseReason(true, true, true)!!.contains("强行停止"))
        assertTrue(BackgroundStatus.pauseReason(false, true, true)!!.contains("更新"))
        assertTrue(BackgroundStatus.pauseReason(false, true, false)!!.contains("移除或停止"))
    }
}
