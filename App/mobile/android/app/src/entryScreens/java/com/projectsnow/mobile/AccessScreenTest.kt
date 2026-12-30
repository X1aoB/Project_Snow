package com.projectsnow.mobile

import android.content.Intent
import android.os.Looper
import android.view.View
import android.view.ViewGroup
import android.webkit.CookieManager
import android.webkit.WebView
import android.widget.TextView
import org.junit.Assert.*
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import org.robolectric.annotation.Implementation
import org.robolectric.annotation.Implements
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode

// Robolectric has no installed WebView provider. Supply only the required
// AndroidX feature and record its binding. The Activity and Portal are real.
@Implements(WebViewFeature::class, isInAndroidSdk = false)
class TestFeatures {
    companion object {
        @JvmStatic @Implementation
        fun isFeatureSupported(feature: String) = feature == WebViewFeature.WEB_MESSAGE_LISTENER
    }
}
@Implements(WebViewCompat::class, isInAndroidSdk = false)
class TestBridge {
    companion object {
        @JvmStatic @Implementation
        fun addWebMessageListener(web: WebView, name: String, origins: Set<String>,
                                  listener: WebViewCompat.WebMessageListener) {
            check(name == "SnowNative" && origins == setOf(Policy.ORIGIN))
            web.tag = "listener-bound"
        }
    }
}

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35, 36, 37], instrumentedPackages = ["androidx.webkit"],
    shadows = [TestFeatures::class, TestBridge::class])
@ConscryptMode(ConscryptMode.Mode.OFF)
class AccessScreenTest {
    private val app get() = RuntimeEnvironment.getApplication()
    private val site = Portal.SITE + "/"
    private val cookies get() = CookieManager.getInstance()
    private fun View.tree(): Sequence<View> = sequence {
        yield(this@tree)
        if (this@tree is ViewGroup) for (i in 0 until childCount) yieldAll(getChildAt(i).tree())
    }

    private fun verifyHome(upgrading: Boolean) {
        assertEquals("https://snow.xiaob.dev/", site)
        val prefs = app.getSharedPreferences("personal-entry-v1", 0)
        cookies.removeAllCookies(null)
        val login = "__Host-snow_session=sns1_" + "L".repeat(43)
        if (upgrading) {
            // An old, inaccessible KeyStore must not be consulted by a public client.
            prefs.edit().putString("entry","unreadable").apply()
            cookies.setCookie(site, login + "; Path=/; Secure; HttpOnly")
            cookies.setCookie(site, "__Host-snow-owner=" + "b".repeat(64) + "; Path=/; Secure; HttpOnly")
            assertTrue(cookies.getCookie(site).contains("__Host-snow-owner="))
        } else assertFalse(prefs.contains("entry"))
        val intent = Intent(if (upgrading) "com.projectsnow.mobile.ACCESS" else Intent.ACTION_MAIN)
        Robolectric.buildActivity(MainActivity::class.java, intent).setup().use { controller ->
            val activity = controller.get()
            val root = activity.window.decorView
            val web = root.tree().filterIsInstance<WebView>().single()
            assertEquals("listener-bound", web.tag)
            val deadline = System.nanoTime() + 5_000_000_000L
            while (web.url != site && System.nanoTime() < deadline) {
                Thread.sleep(10)
                shadowOf(Looper.getMainLooper()).idle()
            }
            assertEquals(site, web.url)
            assertNull(shadowOf(activity).peekNextStartedActivity())
            assertFalse(root.tree().filterIsInstance<TextView>().any {
                it.text.contains("专属") || it.text.contains("配对") || it.text.contains("绑定手机")
            })
            val current = cookies.getCookie(site).orEmpty()
            assertFalse(current.contains("__Host-snow-owner=" + "b".repeat(64)))
            assertTrue(PhoneRequest.session(current) == if (upgrading) login else null)
            assertEquals(upgrading,prefs.contains("entry"))
            assertFalse(PhoneInbox(app).enabled)
            assertFalse(LetterSchedule(app).enabled)
        }
    }

    @Test fun cleanInstallGoesToSiteWithoutPermissionOrPairing() = verifyHome(false)
    @Test fun staleShortcutAndUnreadableGrantKeepAccountAndOpenPublicHome() = verifyHome(true)
}
