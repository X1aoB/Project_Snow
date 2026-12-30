package com.projectsnow.mobile

import android.Manifest
import android.app.Application
import android.webkit.CookieManager
import android.webkit.WebView
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RuntimeEnvironment
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35, 36, 37])
@ConscryptMode(ConscryptMode.Mode.OFF)
class LetterCloseHandshakeTest {
    private val app get() = RuntimeEnvironment.getApplication() as Application
    private val inbox get() = PhoneInbox(app)
    private val letters get() = LetterSchedule(app)
    private val owner = "d".repeat(64)
    private val now = System.currentTimeMillis()
    private val plan = LetterPlan("6f57e4a1-ff9e-4e98-9a8b-4cfe37dd0b61", now + 60000)
    private val alias = "f8da1d3b-887a-4b8f-b5b2-0f7f0a4d19b7"
    private val scope get() = InvitationClock(app).scope()!!

    private fun account() = JSONObject().put("owner", owner)
        .put("actors", JSONArray("[[\"a\",\"角色\"]]"))
        .put("enabled", false)

    private fun login(value: String) {
        val cookies = CookieManager.getInstance()
        cookies.removeAllCookies(null)
        cookies.setCookie(Portal.SITE + "/", "__Host-snow_session=sns1_" + value.repeat(43) + "; Path=/; Secure")
    }

    @Before fun setup() {
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        MessageJob.visible = false
        login("A")
        inbox.clear()
        assertTrue(inbox.scope(account()))
        assertTrue(inbox.enable(true, now = now))
    }

    @After fun cleanup() {
        MessageJob.visible = false
        inbox.clear()
    }

    private fun closeAck(request: LetterSchedule.CloseRequest, state: String) = JSONObject()
        .put("v", 1).put("scope", request.scope).put("binding", request.binding)
        .put("op", request.op).put("state", state)

    @Test fun closeMarkerSurvivesRestartAndNeedsExactRevokeAck() {
        val access = LetterAccess(true, now + 86400000L, "ready", alias)
        assertTrue(letters.enable(scope, plan, now, access, separate = true))
        val request = checkNotNull(letters.requestClose())
        val restarted = LetterSchedule(app)
        assertFalse(restarted.enabled)
        assertEquals(request, restarted.closePending)

        val wrong = closeAck(request, "revoked").put("binding", "e".repeat(64))
        assertFalse(restarted.acknowledgeClose(wrong))
        assertNotNull(restarted.closePending)
        assertTrue(restarted.acknowledgeClose(closeAck(request, "pending")))
        assertNotNull(restarted.closePending)
        assertTrue(restarted.acknowledgeClose(closeAck(request, "revoked")))
        assertNull(LetterSchedule(app).closePending)
    }

    @Test fun bridgeReconcileRequiresSameAliasAndSession() {
        val access = LetterAccess(true, now + 86400000L, "ready", alias)
        assertTrue(letters.enable(scope, plan, now, access, separate = true))
        val request = checkNotNull(letters.requestClose())
        val view = WebView(app)
        val page = LetterPage.attach(view)
        try {
            view.loadUrl(Policy.ORIGIN + "/")
            page.confirmScope()
            val event = JSONObject().put("v", 1).put("planId", plan.id).put("at", plan.at)
                .put("recoverable", true).put("reason", "ready")
                .put("expiresAt", now + 86400000L).put("localGrant", alias)
            assertTrue(page.receive("phoneLetterPlan", event))
            assertTrue(page.receive("phoneLetterReady", JSONObject().put("v", 1)))
            val sent = shadowOf(view).lastEvaluatedJavascript
            assertTrue(sent.contains("forgetLocalLetter"))
            assertTrue(sent.contains(request.scope))
            assertTrue(sent.contains(request.binding))
            assertTrue(sent.contains(request.op))

            login("B")
            page.confirmScope()
            page.reconcileClose()
            assertEquals(sent, shadowOf(view).lastEvaluatedJavascript)
            assertNotNull(LetterSchedule(app).closePending)
        } finally {
            LetterPage.detach(page)
            view.destroy()
        }
    }
}
