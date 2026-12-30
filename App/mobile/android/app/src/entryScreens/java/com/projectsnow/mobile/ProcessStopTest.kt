package com.projectsnow.mobile

import android.Manifest
import android.app.ActivityManager
import android.app.Application
import android.app.ApplicationExitInfo
import android.app.NotificationManager
import android.app.job.JobScheduler
import android.content.Intent
import android.webkit.CookieManager
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.FixMethodOrder
import org.junit.Test
import org.junit.runner.RunWith
import org.junit.runners.MethodSorters
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode
import org.robolectric.shadows.ShadowActivityManager.ApplicationExitInfoBuilder

/** Reconstruct the data an authorized session left in another process.
 * No call to enable the background switch in the new process. */
@RunWith(RobolectricTestRunner::class)
@FixMethodOrder(MethodSorters.NAME_ASCENDING)
@Config(sdk = [35, 36, 37])
@ConscryptMode(ConscryptMode.Mode.OFF)
class ProcessStopTest {
    private val app get() = RuntimeEnvironment.getApplication() as Application
    private val status get() = BackgroundStatus(app)
    private val inbox get() = PhoneInbox(app)
    private val schedule get() = LetterSchedule(app)
    private val jobs get() = app.getSystemService(JobScheduler::class.java)
    private val notices get() = app.getSystemService(NotificationManager::class.java)
    private val now = System.currentTimeMillis()
    private val main get() = app.applicationInfo.processName ?: app.packageName
    private val next = LetterPlan("90bb005f-06f7-478b-8548-c2f663f8f77a",now + 60000)

    @Before fun previousProcess() {
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        MessageJob.visible = false
        inbox.clear()
        CookieManager.getInstance().setCookie(Portal.SITE + "/", "__Host-snow_session=sns1_" + "A".repeat(43) +
            "; Path=/; Secure")
        assertTrue(inbox.scope(JSONObject().put("owner","c".repeat(64))
            .put("actors", JSONArray("""[["a","角色"]]""")).put("enabled",false)
            .put("quiet", JSONObject().put("enabled",false))))
        assertTrue(inbox.enable(true,now=now - 6000))
        app.getSharedPreferences("background-status-v1",0).edit()
            .putString("instance",java.util.UUID.randomUUID().toString())
            .putLong("started",now - 5000).putInt("version",BuildConfig.VERSION_CODE).apply()
        assertTrue(schedule.enable(InvitationClock(app).scope()!!,next,now))
        jobs.cancel(LetterSchedule.ID)
        notices.cancel(BackgroundStatus.ID)
    }

    @After fun close() { inbox.clear() }

    private fun exit(name: String, reason: Int, at: Long = now - 500) {
        shadowOf(app.getSystemService(ActivityManager::class.java)).addApplicationExitInfo(
            ApplicationExitInfoBuilder.newBuilder().setProcessName(name).setPid(111)
                .setTimestamp(at).setReason(reason).build())
    }

    private fun reopen() {
        status.honorUserStop()
        schedule.restore()
        status.refresh()
    }

    private fun assertPaused(notifications: Boolean = true) {
        assertNotNull(status.pausedReason)
        assertFalse(status.enabled)
        assertFalse(schedule.enabled)
        assertNull(schedule.next)
        assertNull(jobs.getPendingJob(LetterSchedule.ID))
        assertFalse(notices.activeNotifications.any { it.id == BackgroundStatus.ID })
        assertFalse(schedule.eligible(next, next.at))
        assertEquals(notifications, inbox.enabled)
    }

    @Test fun aTaskManagerStopMustPrecedeTheAlarmWithTwoNewerRendererExits() {
        exit(main, ApplicationExitInfo.REASON_USER_REQUESTED)
        exit(main + ":renderer1", ApplicationExitInfo.REASON_OTHER, now - 200)
        exit(main + ":renderer2", ApplicationExitInfo.REASON_OTHER, now - 100)
        val manager = app.getSystemService(ActivityManager::class.java)
        assertEquals(listOf(main + ":renderer2", main + ":renderer1", main),
            manager.getHistoricalProcessExitReasons(app.packageName, 0, 0).map { it.processName })
        BackgroundReceiver().onReceive(app, Intent(LetterSchedule.ALARM)
            .putExtra(InvitationClock.DUE, next.at))
        assertPaused()
        assertTrue(status.pausedReason!!.contains("停止"))
        // A retry after the system stop must not restore the old plan.
        reopen()
        assertPaused()
    }

    @Test fun rendererExitDoesNotHideUserStopOfTheApplication() {
        exit(main,ApplicationExitInfo.REASON_USER_REQUESTED)
        exit(main + ":renderer",ApplicationExitInfo.REASON_EXIT_SELF, now - 100)
        reopen()
        assertPaused()
        BackgroundReceiver().onReceive(app, Intent(Intent.ACTION_BOOT_COMPLETED))
        assertPaused()
    }

    @Test fun transientMissingHistoryCannotPermanentlyMaskTheStop() {
        status.honorUserStop()
        exit(main, ApplicationExitInfo.REASON_USER_REQUESTED)
        reopen()
        assertPaused()
    }

    @Test fun feeOnlyGrantStillHonorsExplicitStopWithoutAnyReminderSwitch() {
        status.clear()
        schedule.disable()
        assertTrue(inbox.enable(false))
        app.getSharedPreferences("background-letters-v1",0).edit()
            .putString("scope",InvitationClock(app).scope())
            .putString("binding","a".repeat(64)).putLong("paidAt",now - 5000)
            .putLong("expires",now + 86400000L).putString("plan",next.id).putLong("at",next.at).apply()
        assertTrue(schedule.independent)
        assertFalse(status.enabled || inbox.enabled)
        exit(main,ApplicationExitInfo.REASON_USER_REQUESTED)
        reopen()
        assertPaused(notifications = false)
    }

    @Test fun normalReclamationKeepsTheDeadlineAndIgnoresOtherProcesses() {
        exit(main,ApplicationExitInfo.REASON_LOW_MEMORY)
        exit(main + ":renderer",ApplicationExitInfo.REASON_USER_REQUESTED, now - 100)
        reopen()
        assertTrue(status.enabled && schedule.pending)
        assertEquals(next,schedule.next)
        assertNotNull(jobs.getPendingJob(LetterSchedule.ID))
    }

    @Test fun earlierStopBeforeTheUserOptedInIsNotARevocation() {
        exit(main,ApplicationExitInfo.REASON_USER_REQUESTED,now - 9000)
        exit(main,ApplicationExitInfo.REASON_LOW_MEMORY)
        reopen()
        assertTrue(schedule.pending)
        assertEquals(next,schedule.next)
    }

    @Test fun stopWithoutRendererTakesPrecedenceOverAnAlarmOrResume() {
        exit(main,ApplicationExitInfo.REASON_USER_REQUESTED)
        BackgroundReceiver().onReceive(app, Intent(LetterSchedule.ALARM)
            .putExtra(InvitationClock.DUE, next.at))
        reopen()
        assertPaused()
    }

    @Test fun explicitNewGrantIsNotCancelledByPreviousStop() {
        exit(main,ApplicationExitInfo.REASON_USER_REQUESTED)
        reopen()
        assertPaused()
        assertTrue(status.enable())
        assertNull(status.pausedReason)
        assertFalse(schedule.enabled)
        assertTrue(schedule.enable(InvitationClock(app).scope()!!, next, now))
        reopen()
        assertTrue(schedule.pending)
        assertEquals(next, schedule.next)
    }

    @Test fun rendererAloneCannotAuthorizeAnotherCheck() {
        exit(main + ":renderer",ApplicationExitInfo.REASON_EXIT_SELF)
        reopen()
        assertPaused()
        assertTrue(status.pausedReason!!.contains("无法确认"))
    }

    @Test fun noHistoryRequiresAnExplicitUserDecision() {
        reopen()
        assertPaused()
    }

    @Test fun systemJobChecksExitHistoryBeforeReading() {
        exit(main, ApplicationExitInfo.REASON_USER_REQUESTED)
        exit(main + ":renderer", ApplicationExitInfo.REASON_EXIT_SELF, now - 100)
        val job = org.robolectric.Robolectric.buildService(MessageJob::class.java).create()
        try {
            val params = org.robolectric.shadow.api.Shadow.newInstanceOf(android.app.job.JobParameters::class.java)
            assertFalse(job.get().onStartJob(params))
            assertPaused()
        } finally { job.destroy() }
    }

    @Test fun android10FallbackRequiresNewLetterConsentButKeepsReadOnlyChecks() {
        val owner = inbox.owner
        assertTrue(inbox.scope(JSONObject().put("owner", owner).put("actors", JSONArray())
            .put("enabled",true).put("quiet", JSONObject().put("enabled",false))))
        assertTrue(inbox.enable(true, true))
        assertTrue(inbox.acceptCursor(owner, "adaf36523d14.7"))
        val cloud = inbox.checkpoint()
        assertNotNull(cloud)
        val scope = schedule.scope!!
        schedule.clear()
        // The old process may have persisted the scope and the deadline.
        app.getSharedPreferences("background-letters-v1",0).edit().putString("scope",scope)
            .putString("plan",next.id).putLong("at",next.at).apply()
        schedule.requireCurrentProcessConsent()
        assertFalse(schedule.enabled || schedule.pending)
        assertTrue(status.enabled && inbox.synced)
        assertEquals(cloud, inbox.checkpoint())
        assertTrue(schedule.lastState!!.contains("重新开启"))
        assertTrue(schedule.enable(scope, next, now))
        schedule.requireCurrentProcessConsent()
        assertEquals(next, schedule.next)
        assertTrue(schedule.pending)
    }
}
