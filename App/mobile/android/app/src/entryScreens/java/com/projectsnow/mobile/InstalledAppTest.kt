package com.projectsnow.mobile

import android.Manifest
import android.app.AlertDialog
import android.content.DialogInterface
import android.net.Uri
import android.webkit.WebResourceRequest
import java.security.MessageDigest
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode
import org.robolectric.shadows.ShadowAlertDialog

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35, 36, 37])
@ConscryptMode(ConscryptMode.Mode.OFF)
class InstalledAppTest {
    @Test fun officialControlsStayInsideCutoutAndSystemInsets() {
        Robolectric.buildActivity(MainActivity::class.java).setup().use { controller ->
            val preview = OfficialPage(controller.get())
            var returned = 0
            var updated = false
            preview.show({ returned++ }, { updated = true })
            val popup = org.robolectric.shadows.ShadowDialog.getLatestDialog()!!
            val content = popup.findViewById<android.view.ViewGroup>(android.R.id.content)!!
            val surface = content.getChildAt(0) as android.view.ViewGroup
            val bars = androidx.core.view.WindowInsetsCompat.Builder().setInsets(
                androidx.core.view.WindowInsetsCompat.Type.systemBars(), androidx.core.graphics.Insets.of(8,64,8,36)
            ).setInsets(androidx.core.view.WindowInsetsCompat.Type.displayCutout(),
                androidx.core.graphics.Insets.of(20,80,0,0)).build()
            androidx.core.view.ViewCompat.dispatchApplyWindowInsets(surface,bars)
            surface.measure(android.view.View.MeasureSpec.makeMeasureSpec(900,android.view.View.MeasureSpec.EXACTLY),
                android.view.View.MeasureSpec.makeMeasureSpec(1800,android.view.View.MeasureSpec.EXACTLY))
            surface.layout(0,0,900,1800)
            val bar = surface.getChildAt(0) as android.view.ViewGroup
            assertEquals(2,bar.childCount)
            assertTrue(bar.top >= 80 && bar.left >= 20 && bar.right <= 892)
            assertTrue(surface.getChildAt(1).bottom <= 1764)
            assertFalse(updated)
            bar.getChildAt(0).performClick()
            shadowOf(android.os.Looper.getMainLooper()).idle()
            assertEquals(1,returned)
            assertFalse(updated)
        }
    }

    @Test fun officialFilmNeedsExactUserNavigationAndOpensOnlyInBrowser() {
        Robolectric.buildActivity(MainActivity::class.java).setup().use { controller ->
            val activity = controller.get()
            val preview = OfficialPage(activity)
            var updated = false
            preview.show({}, { updated = true })
            val popup = org.robolectric.shadows.ShadowDialog.getLatestDialog()!!
            val content = popup.findViewById<android.view.ViewGroup>(android.R.id.content)!!
            val viewer = (content.getChildAt(0) as android.view.ViewGroup).getChildAt(1) as android.webkit.WebView
            val client = viewer.webViewClient
            val target = "https://snow.xiaob.dev/official/#trailer"
            assertTrue(viewer.settings.userAgentString.endsWith(" XiaojiOfficialFilm/1 XiaojiOfficialStage/1"))
            client.onPageFinished(viewer, OfficialPage.ENTRY)
            fun navigate(url: String = target, method: String = "GET", main: Boolean = true,
                         tap: Boolean = true, redirected: Boolean = false) =
                client.shouldOverrideUrlLoading(viewer, object : WebResourceRequest {
                    override fun getUrl() = Uri.parse(url)
                    override fun getMethod() = method
                    override fun isForMainFrame() = main
                    override fun isRedirect() = redirected
                    override fun hasGesture() = tap
                    override fun getRequestHeaders() = emptyMap<String, String>()
                })
            assertTrue(navigate(tap = false))
            assertTrue(navigate(main = false))
            assertTrue(navigate(redirected = true))
            assertTrue(navigate(method = "POST"))
            assertFalse(navigate(OfficialPage.ENTRY + "#trailer"))
            for (url in listOf(target + "2", target.replace("#", "?ref=app#"),
                target.replace(".dev/", ".dev.invalid/"), target.replace("https:", "http:"),
                Portal.SITE + "/official/media/film/720p.mp4", Portal.SITE + "/downloads/android/current.json")) {
                assertTrue(navigate(url))
            }
            assertNull(shadowOf(activity).peekNextStartedActivity())
            assertTrue(navigate())
            val opened = shadowOf(activity).nextStartedActivity
            assertEquals(android.content.Intent.ACTION_VIEW, opened.action)
            assertTrue(opened.hasCategory(android.content.Intent.CATEGORY_BROWSABLE))
            assertEquals(target, opened.dataString)
            assertNull(opened.extras)
            assertNull(shadowOf(activity).peekNextStartedActivity())
            assertTrue(preview.showing)
            assertFalse(updated)
            preview.dismiss()
        }
    }

    private val app get() = RuntimeEnvironment.getApplication()
    private val latest get() = ShadowAlertDialog.getLatestAlertDialog() as AlertDialog
    private fun choose(index: Int) {
        val list = latest.listView
        list.performItemClick(list.adapter.getView(index, null, list), index, list.adapter.getItemId(index))
    }

    @Test fun nativeSettingsOptInOnceCanDisableWithoutPairing() {
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        Robolectric.buildActivity(MainActivity::class.java).setup().use { controller ->
            val activity = controller.get()
            val phone = InstalledApp(activity)
            phone.foreground()
            try {
                val owner = PhoneInbox(activity)
                owner.clear()
                owner.scope(JSONObject().put("actors", org.json.JSONArray()).put("owner", ""))
                phone.options()
                assertEquals("小吉终端 " + BuildConfig.VERSION_NAME, shadowOf(latest).title.toString())
                assertEquals("后台提醒 · 需要先登录", latest.listView.adapter.getItem(0))
                assertEquals("开启角色消息通知", latest.listView.adapter.getItem(1))
                assertEquals("检查应用更新", latest.listView.adapter.getItem(2))
                assertEquals("从手机文件更新", latest.listView.adapter.getItem(3))
                assertEquals(4, latest.listView.adapter.count)
                choose(1)
                assertFalse(owner.enabled)
                latest.getButton(DialogInterface.BUTTON_POSITIVE).performClick()
                shadowOf(android.os.Looper.getMainLooper()).idle()
                assertTrue(owner.enabled)
                phone.background()
                phone.foreground()
                phone.options()
                assertEquals("关闭角色消息通知", latest.listView.adapter.getItem(1))
                choose(1)
                assertFalse(owner.enabled)
                phone.options()
                assertEquals(4, latest.listView.adapter.count)
                assertNull(shadowOf(activity).peekNextStartedActivity())
                assertFalse(activity.isFinishing)
            } finally { phone.destroy() }
        }
    }

    @Test fun stoppingCloudChecksWhileNotificationsAreBlockedSurvivesRegrantAndReboot() {
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        Robolectric.buildActivity(MainActivity::class.java).setup().use { controller ->
            val activity = controller.get()
            val phone = InstalledApp(activity)
            val inbox = PhoneInbox(activity)
            val jobs = app.getSystemService(android.app.job.JobScheduler::class.java)
            val owner = "b".repeat(64)
            phone.foreground()
            try {
                inbox.clear()
                assertTrue(inbox.scope(JSONObject().put("actors", org.json.JSONArray())
                    .put("owner", owner).put("enabled", true)))
                assertTrue(inbox.enable(true, true))
                assertTrue(BackgroundStatus(activity).enable())
                assertTrue(inbox.acceptCursor(owner, "adaf36523d14.7"))
                assertNotNull(jobs.getPendingJob(MessageJob.ID))
                phone.background()
                shadowOf(app).denyPermissions(Manifest.permission.POST_NOTIFICATIONS)
                phone.foreground()
                assertFalse(inbox.allowed())
                assertTrue(inbox.synced)
                phone.options()
                val labels = latest.listView.adapter
                choose((0 until labels.count).single { labels.getItem(it) == "关闭云消息后台检查" })
                phone.background()
                shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
                BackgroundReceiver().onReceive(app, android.content.Intent(android.content.Intent.ACTION_BOOT_COMPLETED))
                val restored = PhoneInbox(activity)
                assertTrue(restored.enabled)
                assertTrue(restored.allowed())
                assertTrue(BackgroundStatus(activity).enabled)
                assertFalse(restored.synced)
                assertFalse(restored.acceptCursor(owner, "adaf36523d14.8"))
                assertNull(restored.checkpoint())
                assertNull(jobs.getPendingJob(MessageJob.ID))
            } finally { inbox.clear(); phone.destroy() }
        }
    }

    @Test fun accountOnlySettingsOfferExplicitAccelerationWithoutADeviceLetterOrCloudRecords() {
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        Robolectric.buildActivity(MainActivity::class.java).setup().use { controller ->
            val activity = controller.get()
            val phone = InstalledApp(activity)
            val inbox = PhoneInbox(activity)
            val owner = "b".repeat(64)
            phone.foreground()
            try {
                inbox.clear()
                val cookies = android.webkit.CookieManager.getInstance()
                cookies.removeAllCookies(null)
                cookies.setCookie(Portal.SITE + "/", "__Host-snow_session=sns1_" + "a".repeat(43) + "; Path=/; Secure")
                assertTrue(inbox.scope(JSONObject().put("actors", org.json.JSONArray()).put("owner", owner)))
                assertTrue(inbox.enable(true))
                assertTrue(BackgroundStatus(activity).enable())
                val mail = AccountLetterSchedule(activity)
                assertTrue(mail.confirm(JSONObject().put("v", 1).put("owner", owner)
                    .put("enabled", true).put("expiresAt", System.currentTimeMillis() + 86400000L)))
                val snapshot = mail.checkpoint()!!
                phone.options()
                assertTrue(latest.listView.adapter.getItem(0).toString().startsWith("临时加快收件"))
                choose(0)
                assertEquals("限时收件", shadowOf(latest).title.toString())
                assertTrue(shadowOf(latest).message.toString().contains("5 分钟"))
                assertNull(shadowOf(app).nextStartedService)
                latest.getButton(DialogInterface.BUTTON_POSITIVE).performClick()
                shadowOf(android.os.Looper.getMainLooper()).idle()
                assertEquals(snapshot.generation, shadowOf(app).nextStartedService!!.identifier)
                assertEquals(snapshot, mail.checkpoint())
                assertFalse(inbox.cloud)
                assertFalse(LetterSchedule(activity).enabled)
            } finally { inbox.clear(); phone.destroy() }
        }
    }

    private fun request(path: String, method: String = "GET", document: Boolean = false, range: Boolean = false) =
        object : WebResourceRequest {
            override fun getUrl() = Uri.parse(Policy.ORIGIN + path)
            override fun getMethod() = method
            override fun isForMainFrame() = document
            override fun isRedirect() = false
            override fun hasGesture() = false
            override fun getRequestHeaders() = if (range) mapOf("Range" to "bytes=0-3") else emptyMap<String, String>()
        }

    @Test fun onlyAllowlistedNonDocumentGetCanBeServedLocally() {
        val library = ResidentAssets(app.assets)
        val css = "/__snow_android/13/phone.css"
        assertNull(library.response(request("/__snow_android/12/phone.css")))
        assertNull(library.response(request("/__snow_android/11/phone.css")))
        assertNull(library.response(request("/__snow_android/10/phone.css")))
        assertNull(library.response(request("/__snow_android/9/phone.css")))
        assertNull(library.response(request("/__snow_android/8/phone.css")))
        val response = checkNotNull(library.response(request(css)))
        assertEquals("text/css", response.mimeType)
        assertEquals("private, no-store", response.responseHeaders["Cache-Control"])
        assertTrue(response.data.bufferedReader().use { it.readText() }.contains("data-phone-typing"))
        assertNull(library.response(request(css, document = true)))
        assertNull(library.response(request(css, method = "POST")))
        assertNull(library.response(request(css, range = true)))
        assertNull(library.response(request("/media/missing.webp")))
        assertNull(library.response(request("/public/v2/account")))
    }

    @Test @Config(sdk = [37]) fun packedUrlInventoryIsActuallyReadableByAndroid() {
        assumeTrue(BuildConfig.PACK_ENTRY.isNotEmpty())
        val library = ResidentAssets(app.assets)
        val manifest = JSONObject(app.assets.open("pack.json").bufferedReader().use { it.readText() })
        assertEquals(BuildConfig.PACK_ENTRY, manifest.getString("entry"))
        val files = manifest.getJSONObject("files")
        val prelude = "/* synthetic document prelude */\n".toByteArray()
        val original = library.response(request(BuildConfig.PACK_ENTRY))!!.data.use { it.readBytes() }
        val early = library.response(request(BuildConfig.PACK_ENTRY), prelude)!!.data.use { it.readBytes() }
        assertArrayEquals(prelude + original, early)
        assertNull(library.response(request(BuildConfig.PACK_ENTRY + "?other"), prelude))
        val css = "/__snow_android/13/phone.css"
        assertArrayEquals(library.response(request(css))!!.data.use { it.readBytes() },
            library.response(request(css), prelude)!!.data.use { it.readBytes() })
        val accepted = manifest.optJSONObject("public200") ?: manifest
        if (accepted !== manifest) {
            assertEquals("ba78f4b717f1f3ede1652c13370d3abc8d6cdbc288916be3eaf0d3fdaf995ed5", accepted.getString("index"))
            assertEquals(3911 + manifest.getJSONObject("sets").getJSONObject("ui").getInt("count"), files.length())
        } else assertEquals(3911, files.length())
        assertEquals("/app.d5b4db52fe7918f4.js", accepted.getString("entry"))
        assertEquals("00b14ed336e6a7449b142e719e3bcb8c6cd5fe2c", accepted.getString("source"))
        assertEquals("d5b4db52fe7918f416e93476f304d08c5368dbad82e1ae5df4d33e88dfa7deef", files.getString(accepted.getString("entry")))
        val public146 = manifest.getJSONObject("public146")
        assertEquals("ca04105c28056e68367481be02f99f7afd0e835c", public146.getString("source"))
        assertEquals("/app.877248a1b7e045cb.js", public146.getString("entry"))
        assertEquals("877248a1b7e045cbbc29e21c5433417c93c7fd9411c29f339d38fe7f88684252",
            files.getString(public146.getString("entry")))
        val previous = manifest.getJSONObject("prior")
        assertEquals("848a569983fad62826f34901a39f476341fd55ce", previous.getString("source"))
        assertEquals("/app.6d125ef8d8ea621e.js", previous.getString("entry"))
        assertEquals("6d125ef8d8ea621eb34ea38b8a5281132ae08366217403ab94864e99aabbb725",
            files.getString(previous.getString("entry")))
        val prior = manifest.getJSONObject("rollback")
        val deployed = manifest.getJSONObject("deployed")
        assertEquals("e83f8ad8350af0826c048e501a92914b8de15da4", deployed.getString("source"))
        assertEquals("/app.42718b24e5de1fbb.js", deployed.getString("entry"))
        assertEquals("42718b24e5de1fbbc01aa3f247024d18ea272655490a55ef3f437ed02b2ee3fe",
            files.getString(deployed.getString("entry")))
        assertEquals("d0be15b983b42a941668013e3222357a52b9e050", prior.getString("source"))
        assertEquals("/app.178ff6c66ed461f7.js", prior.getString("entry"))
        val legacy = manifest.getJSONObject("legacy")
        assertEquals("fe8a6342ed09dfe6566e69eb39ea38d0ee83bede", legacy.getString("source"))
        assertEquals("/app.5de4ad2374527506.js", legacy.getString("entry"))
        assertTrue(files.has(legacy.getString("entry")))
        assertTrue(files.has(prior.getString("entry")))
        assertTrue(files.has(BuildConfig.PACK_ENTRY))
        for (path in listOf("/app.0bb11a133bfe3d0a.js", "/app.5de4ad2374527507.js",
            "/app.178ff6c66ed461f8.js", "/app.fb0f2f6930b70d1a.js", "/__snow_android/7/phone.css",
            "/index.html", "/public/v2/account/voice-auto", "/public/v2/account/group-speech")) {
            assertNull(path, library.response(request(path)))
        }
        val suffixes = mapOf(
            BuildConfig.PACK_ENTRY to emptyList(),
            accepted.getString("entry") to emptyList(),
            public146.getString("entry") to emptyList(),
            previous.getString("entry") to emptyList(),
            deployed.getString("entry") to emptyList(),
            prior.getString("entry") to listOf("site-events.js", "site-142.js", "site-sync.js"),
            legacy.getString("entry") to listOf("site-141.js", "site-sync.js")
        )
        assertEquals(suffixes.keys, files.keys().asSequence().filter { it.startsWith("/app.") }.toSet())
        for (path in suffixes.keys) {
            assertNull(library.response(request(path, document = true)))
            assertNull(library.response(request(path, range = true)))
            assertNull(library.response(request(path, method = "POST")))
            for (variant in listOf("$path?retry=1", "$path#x", "/ui$path", "/../$path")) {
                assertNull(variant, library.response(request(variant)))
            }
            assertNull(ResidentAssets.path(Policy.ORIGIN + ".invalid" + path))
        }
        for (path in files.keys()) {
            assertEquals(path, path, ResidentAssets.path(Policy.ORIGIN + path))
            val response = checkNotNull(library.response(request(path))) { path }
            val all = response.data.use { it.readBytes() }
            val names = suffixes[path]
            val content = if (names != null) {
                val suffix = names.fold(byteArrayOf()) { bytes, name -> bytes + app.assets.open(name).use { it.readBytes() } }
                assertArrayEquals(suffix, all.copyOfRange(all.size - suffix.size, all.size))
                all.copyOf(all.size - suffix.size)
            } else all
            val hash = MessageDigest.getInstance("SHA-256").digest(content).joinToString("") {
                (it.toInt() and 255).toString(16).padStart(2, '0')
            }
            assertEquals(path, files.getString(path), hash)
        }
    }
}
