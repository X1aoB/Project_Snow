package com.projectsnow.mobile

import android.Manifest
import android.app.Application
import android.app.Notification
import android.app.NotificationManager
import android.app.job.JobScheduler
import android.webkit.CookieManager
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
@Config(sdk = [35,36,37])
@ConscryptMode(ConscryptMode.Mode.OFF)
class InvitationClockTest {
    private val app get() = RuntimeEnvironment.getApplication() as Application
    private val notices get() = app.getSystemService(NotificationManager::class.java)
    private val jobs get() = app.getSystemService(JobScheduler::class.java)
    private val clock get() = InvitationClock(app)
    private val inbox get() = PhoneInbox(app)
    private val owner = "e".repeat(64)
    private val now = java.time.Instant.parse("2026-12-17T03:00:00Z").toEpochMilli()
    private val due = now + 3600000L
    private fun account(id: String = owner, quiet: Boolean = false) = JSONObject()
        .put("owner", id).put("enabled", false).put("actors", JSONArray("""[["a","角色"]]"""))
        .put("quiet", JSONObject().put("enabled",quiet).put("start","00:00").put("end","08:00").put("timeZone","UTC"))

    private fun login(letter: String) {
        val manager = CookieManager.getInstance()
        manager.removeAllCookies(null)
        manager.setCookie(Portal.SITE + "/", "__Host-snow_session=sns1_" + letter.repeat(43) + "; Path=/; Secure")
    }

    @Before fun setup() {
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        inbox.clear()
        login("A")
        inbox.scope(account())
    }

    @Test fun optInIsIndependentOfCloudAndAConfirmedPlanFiresOnceWhileBackgrounded() {
        assertFalse(inbox.cloud)
        assertFalse(inbox.enabled)
        assertFalse(clock.enabled)
        assertFalse(clock.plan(due, now))
        assertFalse(clock.pending)
        assertFalse(clock.enable("wrong", due, now))
        assertTrue(clock.enable(clock.scope()!!, due, now))
        val job = jobs.getPendingJob(InvitationClock.ID)!!
        assertEquals(setOf("at"), job.extras.keySet())
        assertEquals(3600000L, job.minLatencyMillis)
        assertFalse(job.isPeriodic)
        assertTrue(job.isPersisted)
        assertNull(job.requiredNetwork)
        assertTrue(clock.plan(due, now + 1000))
        assertEquals(due,clock.due)
        jobs.cancelAll()
        clock.foreground(now + 3590000L)
        assertEquals(10000L, jobs.getPendingJob(InvitationClock.ID)!!.minLatencyMillis)
        assertTrue(clock.fire(due,false,due))
        assertFalse(clock.fire(due,false,due))
        assertFalse(clock.plan(due,now))
        val notice = notices.activeNotifications.single().notification
        assertEquals(Notification.CATEGORY_REMINDER, notice.category)
        assertEquals("来信检查时间到了", notice.extras.getCharSequence(Notification.EXTRA_TITLE))
        assertEquals("定时提醒",notice.publicVersion.extras.getCharSequence(Notification.EXTRA_TEXT))
        assertEquals(Notification.VISIBILITY_PRIVATE,notice.visibility)
        assertTrue(shadowOf(notice.contentIntent).savedIntent.extras == null)
        clock.foreground(due)
        assertTrue(notices.activeNotifications.isEmpty())
    }

    @Test fun switchedAccountSessionOrConsentRevokesTheTask() {
        assertTrue(clock.enable(clock.scope()!!,due,now))
        login("B")
        assertFalse(clock.fire(due,false,due))
        assertFalse(clock.enabled)
        assertTrue(clock.enable(clock.scope()!!,due,now))
        inbox.scope(account("a".repeat(64)))
        assertFalse(clock.enabled)
        assertFalse(clock.pending)
        assertTrue(clock.enable(clock.scope()!!,due,now))
        clock.clear()
        assertFalse(clock.fire(due,false,due))
        inbox.scope(account(""))
        assertNull(clock.scope())
    }

    @Test fun unsupportedSiteWithdrawsOnlyThePlanAndLoginChangeRevokesThePreference() {
        assertTrue(clock.enable(clock.scope()!!,due,now))
        clock.withdraw()
        assertTrue(clock.enabled)
        clock.foreground(now+1)
        assertFalse(clock.pending)
        assertFalse(clock.fire(due,false,due))
        assertTrue(clock.plan(due,now+2))
        assertEquals(due,clock.due)
        assertFalse(clock.plan(now+131*60000L,now))
        assertFalse(clock.pending)
        assertTrue(clock.plan(due,now+3))
        login("B")
        assertFalse(clock.fire(due,false,due))
        assertFalse(clock.enabled)
        assertTrue(notices.activeNotifications.isEmpty())
    }

    @Test fun actualArrivalReplacementSilenceForegroundRevocationAndStaleDeadlinesSuppressNotices() {
        assertTrue(clock.enable(clock.scope()!!,due,now))
        assertTrue(clock.plan(due+1,now))
        assertFalse(clock.fire(due,false,due))
        assertTrue(clock.pending)
        inbox.deliver(Arrival("thread","a","a","m",now),owner,now=now)
        assertFalse(clock.pending)
        assertFalse(clock.plan(due+1,now))
        assertTrue(clock.plan(due+2,now))
        assertFalse(clock.fire(due+2,true,due+2))
        assertTrue(clock.plan(due+3,now))
        assertFalse(clock.fire(due+3,false,due+3600000L))
        inbox.scope(account(quiet=true))
        assertTrue(clock.plan(due+4,now))
        assertFalse(clock.fire(due+4,false,due+4))
        inbox.scope(account())
        assertTrue(clock.plan(due+5,now))
        assertTrue(clock.plan(0,now))
        assertFalse(clock.pending)
        assertTrue(clock.plan(due+6,now))
        shadowOf(app).denyPermissions(Manifest.permission.POST_NOTIFICATIONS)
        assertFalse(clock.fire(due+6,false,due+6))
        assertTrue(notices.activeNotifications.isEmpty())
    }
}
