package com.projectsnow.mobile

import android.content.Intent
import android.net.Uri
import android.os.Looper
import android.view.View
import android.webkit.ValueCallback
import android.webkit.TestResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import java.time.Duration
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode
import org.robolectric.annotation.Implementation
import org.robolectric.annotation.Implements

/** Supply only the missing AndroidX transport. Use the actual activity,
 * timeout runnable, WebViewClient, loading cover and one-shot notification. */
@Implements(value = WebViewFeature::class, isInAndroidSdk = false)
class MessageSupport {
    companion object {
        @JvmStatic @Implementation
        fun isFeatureSupported(feature: String): Boolean = feature == WebViewFeature.WEB_MESSAGE_LISTENER
    }
}

@Implements(value = WebViewCompat::class, isInAndroidSdk = false)
class MessageTransport {
    companion object {
        @JvmStatic @Implementation
        fun addWebMessageListener(web: WebView, name: String, origins: Set<String>,
                                  listener: WebViewCompat.WebMessageListener) {
            assertEquals("SnowNative", name)
            assertEquals(setOf(Policy.ORIGIN), origins)
        }
    }
}

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35, 36, 37], shadows = [MessageSupport::class, MessageTransport::class],
    instrumentedPackages = ["androidx.webkit"])
@ConscryptMode(ConscryptMode.Mode.OFF)
class LateReadyTest {
    private val url = Policy.ORIGIN + "/#list"

    private inner class Screen(val activity: MainActivity) {
        private fun <T> field(name: String): T {
            val field = MainActivity::class.java.getDeclaredField(name)
            field.isAccessible = true
            @Suppress("UNCHECKED_CAST")
            return field.get(activity) as T
        }
        val web get() = field<WebView>("web")
        val client get() = checkNotNull(shadowOf(web).webViewClient)
        val visible get() = field<View>("cover").visibility == View.GONE
        val retry get() = field<View>("retry")
        val pending get() = field<Boolean>("inbox") && field<String>("noticeTicket").isNotEmpty()

        fun navigate(target: String = url) {
            web.loadUrl(target) // ShadowWebView is entirely in memory.
            client.onPageStarted(web, target, null)
        }

        fun finish(): ValueCallback<String> {
            client.onPageFinished(web, web.url!!)
            assertTrue(shadowOf(web).lastEvaluatedJavascript.contains("chat-app"))
            return checkNotNull(shadowOf(web).lastEvaluatedJavascriptCallback)
        }

        fun advance(seconds: Long = 31) {
            shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(seconds))
        }

        fun message(op: String, args: JSONObject = JSONObject()) {
            // Inject a validated top-level message at the native dispatcher.
            // The origin listener itself is exercised by the device probe.
            val receive = MainActivity::class.java.getDeclaredMethod("receive", String::class.java,
                Function1::class.java)
            receive.isAccessible = true
            val sink: (String) -> Unit = {}
            receive.invoke(activity, JSONObject().put("v",1).put("id",1).put("op",op).put("args",args).toString(), sink)
        }

        fun request(document: Boolean) = object : WebResourceRequest {
            override fun getUrl(): Uri = Uri.parse(if (document) this@LateReadyTest.url else Policy.ORIGIN + "/public/v2/account")
            override fun getMethod() = "GET"
            override fun isForMainFrame() = document
            override fun isRedirect() = false
            override fun hasGesture() = false
            override fun getRequestHeaders() = emptyMap<String,String>()
        }

        fun reject(code: Int, document: Boolean = true) {
            client.onReceivedHttpError(web, request(document), WebResourceResponse("text/plain", "UTF-8",
                code, "Unavailable", emptyMap(), "".byteInputStream()))
        }

        fun waiting() {
            assertFalse(visible)
            assertTrue(pending)
            assertEquals(View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS, web.importantForAccessibility)
        }

        fun opened() {
            assertTrue(visible)
            assertFalse(pending)
            assertEquals(View.IMPORTANT_FOR_ACCESSIBILITY_AUTO, web.importantForAccessibility)
            assertTrue(shadowOf(web).lastEvaluatedJavascript.contains("SnowPhone?.open"))
        }
    }

    private fun run(block: Screen.() -> Unit) {
        val intent = Intent("com.projectsnow.mobile.INBOX").putExtra("ticket", java.util.UUID.randomUUID().toString())
        Robolectric.buildActivity(MainActivity::class.java, intent).setup().use { controller ->
            val screen = Screen(controller.get())
            screen.navigate()
            screen.block()
        }
    }

    @Test fun onlyTheBoundAppDocumentCanSubmitAnExactAccountRead() = run {
        finish().onReceiveValue("true")
        val inbox = PhoneInbox(activity)
        shadowOf(activity.application).grantPermissions(android.Manifest.permission.POST_NOTIFICATIONS)
        val owner = "b".repeat(64)
        val session = java.util.UUID.randomUUID().toString()
        val id = "proactive:" + java.util.UUID.randomUUID()
        val receipt = JSONObject().put("v",1).put("owner",owner).put("sessionId",session)
            .put("room","char1").put("messageId",id)
        val cookies = android.webkit.CookieManager.getInstance()
        cookies.removeAllCookies(null)
        cookies.setCookie(Portal.SITE + "/", "__Host-snow_session=sns1_" + "a".repeat(43) + "; Path=/; Secure")
        try {
            inbox.clear()
            assertTrue(inbox.enable(true))
            message("phoneScope", JSONObject().put("actors", org.json.JSONArray()).put("owner",owner))
            val scope = InvitationClock(activity).scope()!!
            val first = Arrival("thread", "char1", "char1", id, System.currentTimeMillis())
            message("phoneLetterRead", receipt)
            assertTrue(inbox.acknowledgedLetters(scope, session)(first))
            navigate()
            val second = first.copy(id = "proactive:" + java.util.UUID.randomUUID())
            message("phoneLetterRead", receipt.put("messageId", second.id))
            assertFalse(inbox.acknowledgedLetters(scope, session)(second))
        } finally { inbox.clear(); cookies.removeAllCookies(null) }
    }

    @Test fun afterThirtySecondsTrustedDomCanConsumeNotificationOnce() = run {
        val answer = finish()
        advance(29)
        waiting()
        assertEquals(View.GONE, retry.visibility)
        advance(2)
        waiting()
        assertEquals(View.VISIBLE, retry.visibility)
        answer.onReceiveValue("true")
        opened()
        web.evaluateJavascript("alreadyOpened()", null)
        message("ready")
        advance()
        assertEquals("alreadyOpened()", shadowOf(web).lastEvaluatedJavascript)
        assertFalse(pending)
    }

    @Test fun sameDocumentReadyBeforeDelayedDomIsEnough() = run {
        val answer = finish()
        advance()
        waiting()
        message("ready")
        opened()
        web.evaluateJavascript("alreadyOpened()", null)
        answer.onReceiveValue("true")
        assertEquals("alreadyOpened()",shadowOf(web).lastEvaluatedJavascript)
    }

    @Test fun sameWebViewNewEpochAndOldTimersDoNotAcknowledgeTheNewDocument() = run {
        val old = finish()
        advance(24)
        navigate(Policy.ORIGIN + "/index.html#home")
        val current = finish()
        old.onReceiveValue("true")
        advance(8)
        waiting()
        assertEquals(View.GONE, retry.visibility)
        current.onReceiveValue("true")
        opened()
    }

    @Test fun reconnectNeverConsumesTheTicketInTheRetiredWebView() = run {
        val prior = web
        val old = finish()
        advance()
        assertTrue(retry.performClick())
        assertNotSame(prior, web)
        navigate()
        val fresh = finish()
        old.onReceiveValue("true")
        waiting()
        fresh.onReceiveValue("true")
        opened()
    }

    @Test fun explicitDenialsCannotRecoverWithLateCallbacks() {
        for (status in listOf(401,403,500,502,503)) run {
            val reply = finish()
            advance()
            reject(status)
            reply.onReceiveValue("true")
            message("ready")
            waiting()
            assertEquals(View.VISIBLE, retry.visibility)
        }
    }

    @Test fun missingApplicationMarkerNeverExposesTheAccessGateAsTheInbox() = run {
        val marker = finish()
        advance()
        marker.onReceiveValue("false")
        message("ready")
        waiting()
    }

    @Test fun networkErrorsAndUnavailableAreFinalUntilRetry() {
        for (network in listOf(true,false)) run {
            val late = finish()
            advance()
            if (network) client.onReceivedError(web, request(true), TestResourceError())
            else message("unavailable")
            late.onReceiveValue("true")
            message("ready")
            waiting()
        }
    }

    @Test fun aFailedSubrequestIsNeitherAnAccessGrantNorAMainDocumentFailure() = run {
        val dom = finish()
        reject(403, document = false)
        advance()
        waiting()
        dom.onReceiveValue("true")
        opened()
    }

    @Test fun lateReadyCannotRecoverARejectedNavigation() = run {
        val old = finish()
        advance()
        navigate(Policy.ORIGIN + "/not-an-app")
        old.onReceiveValue("true")
        message("ready")
        waiting()
    }
}
