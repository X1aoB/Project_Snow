package com.projectsnow.mobile

import android.content.Context
import android.webkit.CookieManager
import java.io.File
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode
import android.os.Looper

/** Executed against a Git archive of the original client only. Never uses a real grant. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
@ConscryptMode(ConscryptMode.Mode.OFF)
class LegacyPublicTest {
    @Test fun pairingIsNotAnAccount() = PairingTestKeys.withKey {
        val app = RuntimeEnvironment.getApplication()
        val mock = LocalHttps()
        mock.install()
        val cm = CookieManager.getInstance()
        val old = BuildConfig.VERSION_CODE
        check(old in 9..10)
        val home = Portal.SITE + "/"
        val root = File(checkNotNull(System.getenv("SNOW_CHANNEL_LAB")))
        val feed = File(root, "current.json")
        val report = JSONObject()
        val inbox = PhoneInbox(app)
        mock.login = "__Host-snow_session=sns1_"+"C".repeat(43)
        cm.setCookie(home, mock.login+"; Path=/; Secure")
        for (mode in listOf("clean","expired","paired")) {
            if (mode == "expired") mock.provision(app)
            val stored = mode != "clean"
            mock.paths.clear()
            mock.serve = { url, sent ->
                // A public router ignores any obsolete gate value.
                check(sent == (stored || url.startsWith("/public/")))
                when (url) {
                    "/downloads/android/current.json" -> LocalHttps.Reply(200) { feed.inputStream() }
                    "/official/" -> LocalHttps.Reply(200,"text/html") { "public".byteInputStream() }
                    "/public/v2/account" -> LocalHttps.Reply(200) { "{}".byteInputStream() }
                    else -> error("unexpected URL")
                }
            }
            var ready: Boolean? = null
            Portal.beforeLoad(app, java.util.concurrent.Executor { it.run() }) { ready = it }
            shadowOf(Looper.getMainLooper()).idle()
            assertEquals(true,ready)
            val canRead = runCatching { PhoneRequest(app).official("/official/").decodeToString() }.getOrNull()=="public"
            assertEquals(old == 9 || stored,canRead)
            assertEquals(canRead,mock.paths.contains("/official/"))
            val version = PhoneRequest(app).update { JSONObject(it.readBytes().decodeToString()).getInt("code") }
            assertTrue(version >= 10)
            PhoneRequest(app).account(mock.login) { assertEquals(2,it.readBytes().size) }
            inbox.scope(JSONObject().put("owner","a".repeat(64)).put("actors",JSONArray()))
            val available = InvitationClock(app).scope() != null
            assertEquals(stored,available)
            report.put(mode, JSONObject().put("official",canRead).put("accountRequest",true)
                .put("feed",version).put("reminderScope",available).put("homePrepared",ready ?: "callback unavailable"))
        }
        File(root,"legacy-$old.json").writeText(report.toString(2))
    }
}

// Available only in the archived release 9 and 10 test trees.
internal fun LocalHttps.provision(app: Context) {
    val grant = ByteArray(32).also { java.security.SecureRandom().nextBytes(it) }
    gate = Portal.session(grant).substringBefore(';')
    val wrap = Vault::class.java.getDeclaredMethod("wrap", String::class.java, ByteArray::class.java)
    wrap.isAccessible = true
    val encrypted = wrap.invoke(Vault(app),"entry",grant) as String
    app.getSharedPreferences("personal-entry-v1",0).edit().putString("entry",encrypted).commit()
    check(Vault(app).access()?.contentEquals(grant) == true)
}

// Adapter for archived clients whose update channel could still carry a site grant.
internal object ChannelState {
    fun run(test: () -> Unit) = PairingTestKeys.withKey(test)
    fun expired(mock: LocalHttps, context: Context) = mock.provision(context)
    fun hasState(context: Context) = Vault(context).hasAccess()
}
