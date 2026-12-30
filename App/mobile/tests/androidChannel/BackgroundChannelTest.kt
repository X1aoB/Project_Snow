package com.projectsnow.mobile

import android.Manifest
import android.app.Application
import android.app.NotificationManager
import android.app.job.JobParameters
import android.webkit.CookieManager
import java.io.File
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode
import org.robolectric.shadow.api.Shadow

/** Dedicated test JVM; actual service, synthetic OS scheduling and HTTPS. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
@ConscryptMode(ConscryptMode.Mode.OFF)
class BackgroundChannelTest {
    private val owner = "a".repeat(64)
    private val sid = java.util.UUID.randomUUID().toString()
    private val other = java.util.UUID.randomUUID().toString()
    private val cursor = "abcdefabcdef.1"
    private val account = JSONObject().put("signed_in",true).put("session_id",sid).put("history_scope",owner)
        .put("records",JSONObject().put("enabled",true).put("owner_tag",owner))
    private fun scope(id: String = owner) = JSONObject().put("owner",id).put("enabled",true)
        .put("actors",JSONArray("""[["a","角色"]]""")).put("quiet",JSONObject().put("enabled",false))

    private fun page(n: Int) = JSONObject().put("cursor","abcdefabcdef."+(n+1)).put("more",n<12)
        .put("blocks",if (n == 6) JSONArray() else JSONArray().put(JSONObject().put("stream_id","thread:a")
            .put("origin",other).put("records",JSONArray().put(JSONObject().put("id","m:m$n")
                .put("data",JSONObject().put("id","m$n").put("role","assistant").put("characterId","a")
                    .put("status","sent").put("createdAt",System.currentTimeMillis()+n)
                    .put("contentBlocks",JSONArray().put(JSONObject())))))))
        .put("clears", if (n==6) JSONArray().put(JSONObject().put("stream_id","thread:a")
            .put("cleared_ms",System.currentTimeMillis())) else JSONArray())

    @Test fun realBackgroundJobAndInterruptedReads() {
        val app = RuntimeEnvironment.getApplication() as Application
        val notices = app.getSystemService(NotificationManager::class.java)
        val mock = LocalHttps()
        mock.install()
        val site = File(checkNotNull(System.getenv("SNOW_LOCAL_SITE")))
        val assets = OfficialPage.files
        assertEquals(30,assets.size)
        fun source(path: String) = File(site,path.removePrefix("/official/").ifEmpty { "index.html" })
        mock.serve = { target,authenticated ->
            check(assets.containsKey(target))
            check(!authenticated)
            LocalHttps.Reply(200,assets.getValue(target),source(target).length()) { source(target).inputStream() }
        }
        val state = app.getSharedPreferences("personal-entry-v1",0)
        assertFalse(state.contains("entry"))
        for (path in assets.keys) {
            assertArrayEquals(source(path).readBytes(), PhoneRequest(app).official(path))
        }
        assertEquals(30,mock.paths.size)
        mock.paths.clear()
        state.edit().putString("entry","unreadable").commit()
        CookieManager.getInstance().setCookie(Portal.SITE+"/","__Host-snow-owner="+"c".repeat(64)+"; Path=/; Secure")
        val budget = OfficialPage.ResourceBudget()
        var volume = 0L
        for (path in assets.keys) {
            budget.open { PhoneRequest(app).official(path) }!!.use {
                val bytes = it.readBytes()
                assertArrayEquals(source(path).readBytes(), bytes)
                volume += bytes.size
            }
        }
        repeat(9) {
            for (path in assets.keys.filter { it.contains("/media/stage/") }) {
                budget.open { PhoneRequest(app).official(path) }!!.use { volume += it.readBytes().size }
            }
        }
        assertTrue(volume > 32 * 1024 * 1024)
        val total = mock.paths.size
        assertEquals(30 + 9 * 8,total)
        for (path in listOf("/official/../","/official/?x","/downloads/android/current.json","/public/v2/account")) {
            assertTrue(runCatching { PhoneRequest(app).official(path) }.isFailure)
        }
        assertEquals(total,mock.paths.size)
        mock.serve = { _, _ -> LocalHttps.Reply(403) }
        for (path in assets.keys) {
            val denied = runCatching { PhoneRequest(app).official(path) }.exceptionOrNull()
            assertEquals(403,(denied as? StatusFailure)?.status)
        }
        for (bad in listOf(LocalHttps.Reply(302), LocalHttps.Reply(200, "text/html"),
            LocalHttps.Reply(200, "text/javascript", 4194305))) {
            mock.serve = { _, _ -> bad }
            assertNull(budget.open { PhoneRequest(app).official("/official/stage.js") })
        }
        mock.login = "__Host-snow_session=sns1_"+"P".repeat(43)
        CookieManager.getInstance().setCookie(Portal.SITE+"/",mock.login+"; Path=/; Secure")
        val inbox = PhoneInbox(app)
        val accountRequests = mock.paths.size
        assertTrue(runCatching { PhoneRequest(app).account("") { it.readBytes() } }.isFailure)
        assertTrue(runCatching { PhoneRequest(app).account(mock.login + "; unrelated=x") { it.readBytes() } }.isFailure)
        assertEquals(accountRequests,mock.paths.size)
        mock.serve = { path,sent ->
            check(!sent && path == "/downloads/android/current.json")
            LocalHttps.Reply(200) { "{}".byteInputStream() }
        }
        PhoneRequest(app).update { assertEquals(2,it.readBytes().size) }
        val receipt = JSONObject().put("official_clean",30).put("official_stale",30)
            .put("stage_reloads", 9).put("official_volume", volume).put("official_revoked",30)
        for (mode in listOf("hidden","foreground","switch","revoked","busy","stop","loginExpired","throttle")) {
            shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
            inbox.clear()
            notices.cancelAll()
            assertTrue(inbox.scope(scope()))
            assertTrue(inbox.enable(true,true))
            assertTrue(inbox.acceptCursor(owner,cursor))
            MessageJob.visible = mode == "foreground"
            val reached = CountDownLatch(1)
            val proceed = CountDownLatch(1)
            mock.paths.clear()
            mock.serve = { target,authorized ->
                check(authorized)
                if (target == "/public/v2/account") {
                    if (mode=="loginExpired") LocalHttps.Reply(401)
                    else LocalHttps.Reply(200) { account.toString().byteInputStream() }
                } else {
                    check(target.startsWith("/public/v2/records?cursor=abcdefabcdef."))
                    val index = target.substringAfterLast('.').toInt()
                    if (index == 2 && mode in setOf("busy","switch","revoked","stop")) {
                        reached.countDown()
                        check(proceed.await(5,TimeUnit.SECONDS))
                    }
                    if (mode=="throttle") LocalHttps.Reply(429) else LocalHttps.Reply(200) { page(index).toString().byteInputStream() }
                }
            }
            val controller = Robolectric.buildService(MessageJob::class.java).create()
            val job = controller.get()
            val params = Shadow.newInstanceOf(JobParameters::class.java)
            try {
                val started = job.onStartJob(params)
                if (mode == "foreground") {
                    assertFalse(started)
                    assertTrue(mock.paths.isEmpty())
                } else {
                    assertTrue(started)
                    if (mode in setOf("busy","switch","revoked","stop")) {
                        assertTrue(reached.await(8,TimeUnit.SECONDS))
                        when (mode) {
                            "busy" -> { MessageJob.visible=true; MessageJob.visible=false }
                            "switch" -> inbox.scope(scope("b".repeat(64)))
                            "revoked" -> shadowOf(app).denyPermissions(Manifest.permission.POST_NOTIFICATIONS)
                            "stop" -> assertTrue(job.onStopJob(params))
                        }
                        proceed.countDown()
                    }
                    if (mode != "stop") {
                        val end = System.nanoTime()+TimeUnit.SECONDS.toNanos(12)
                        while (!shadowOf(job).isJobFinished && System.nanoTime()<end) {
                            shadowOf(android.os.Looper.getMainLooper()).idle()
                            Thread.sleep(10)
                        }
                        assertTrue(mode,shadowOf(job).isJobFinished)
                    } else {
                        Thread.sleep(50)
                        shadowOf(android.os.Looper.getMainLooper()).idle()
                    }
                }
                if (mode=="hidden") {
                    assertEquals(13,mock.paths.size)
                    assertEquals("abcdefabcdef.13",inbox.checkpoint()?.cursor)
                    assertEquals(1,notices.activeNotifications.size)
                    assertTrue(inbox.checkedAt>0 && inbox.due == inbox.checkedAt + MessageJob.INTERVAL)
                } else {
                    assertTrue(mode,notices.activeNotifications.isEmpty())
                    if (mode in setOf("switch","revoked","loginExpired")) assertNull(inbox.checkpoint())
                    else assertEquals(cursor,inbox.checkpoint()?.cursor)
                    if (mode == "throttle") assertTrue(shadowOf(job).isRescheduleNeeded)
                }
                receipt.put(mode,JSONObject().put("reads",mock.paths.size).put("alerts",notices.activeNotifications.size))
            } finally {
                proceed.countDown()
                controller.destroy()
            }
        }
        File(checkNotNull(System.getenv("SNOW_CHANNEL_LAB")),"background.json").writeText(receipt.toString(2))
    }
}
