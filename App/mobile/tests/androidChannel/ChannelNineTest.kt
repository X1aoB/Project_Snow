package com.projectsnow.mobile

import android.app.AlertDialog
import android.content.DialogInterface
import android.content.Intent
import android.content.pm.ApplicationInfo
import android.content.pm.PackageInfo
import android.content.pm.Signature
import android.content.pm.SigningInfo
import android.provider.Settings
import android.webkit.CookieManager
import java.io.File
import java.util.concurrent.TimeUnit
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode
import org.robolectric.shadows.ShadowAlertDialog
import org.robolectric.shadows.ShadowToast

/** Compile against each unchanged Android source in an isolated copy. The
 * OS package parser is a shadow; apksigner and aapt independently supply
 * verified identities and public signing certificates for this test. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
@ConscryptMode(ConscryptMode.Mode.OFF)
class ChannelNineTest {
    private val root = File(checkNotNull(System.getenv("SNOW_CHANNEL_LAB")))
    private val manifest = File(root,"current.json")
    private val feed = JSONObject(manifest.readText())
    private val version = feed.getString("version")
    private val code = feed.getLong("code")
    private val candidate = File(root,"Xiaoji-$version-$code.apk")
    private val installedCode = BuildConfig.VERSION_CODE
    private val publicKey = File(root,"certificate.der").readBytes()
    private val latest get() = ShadowAlertDialog.getLatestAlertDialog() as AlertDialog

    // AndroidX SimplePathStrategy uses literal "/" when checking root
    // containment. Under Robolectric only, java.io.File returns Windows "\"
    // paths. Normalize both inputs to that exact AndroidX check, keeping
    // the actual manifest, XML roots, URI generation and containment logic.
    private class AndroidPath(private val original: File) : File(original.path) {
        override fun getPath() = original.path.replace('\\','/')
        override fun getCanonicalPath() = original.canonicalPath.replace('\\','/')
    }

    @Suppress("UNCHECKED_CAST")
    private fun androidPathSemantics(activity: MainActivity, accepted: File) {
        if (File.separatorChar != '\\') return
        val authority = activity.packageName + ".exports"
        val plain = runCatching { androidx.core.content.FileProvider.getUriForFile(activity,authority,accepted) }
        if (plain.isSuccess) return
        check(plain.exceptionOrNull()?.message?.startsWith("Failed to find configured root") == true)
        val cacheField = androidx.core.content.FileProvider::class.java.getDeclaredField("sCache")
        cacheField.isAccessible = true
        val cache = cacheField.get(null) as MutableMap<String,Any>
        val real = cache.getValue(authority)
        val rootsField = real.javaClass.getDeclaredField("mRoots")
        rootsField.isAccessible = true
        val roots = rootsField.get(real) as MutableMap<String,File>
        assertEquals(accepted.parentFile!!.canonicalFile,roots.getValue("updates").canonicalFile)
        for ((key,file) in roots.toMap()) roots[key]=AndroidPath(file)
        cache[authority] = java.lang.reflect.Proxy.newProxyInstance(real.javaClass.classLoader,real.javaClass.interfaces) {
            _,method,args ->
            method.isAccessible=true
            val normalized = args.orEmpty().map { if (it is File) AndroidPath(it) else it }.toTypedArray()
            method.invoke(real,*normalized)
        }
        check(runCatching {
            androidx.core.content.FileProvider.getUriForFile(activity,authority,
                File(activity.cacheDir,"verified-updates-unrelated/upgrade.apk"))
        }.isFailure)
    }

    private fun signers(bytes: ByteArray = publicKey) = SigningInfo().apply {
        shadowOf(this).setSignatures(arrayOf(Signature(bytes)))
    }
    private fun next() = PackageInfo().apply {
        packageName = "com.projectsnow.mobile"
        longVersionCode = code
        versionName = version
        signingInfo = signers()
        applicationInfo = ApplicationInfo().apply { flags = 0 }
    }

    private fun waitFor(stage: String, ready: () -> Boolean) {
        val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(90)
        do {
            shadowOf(android.os.Looper.getMainLooper()).idle()
            if (ready()) return
            Thread.sleep(20)
        } while (System.nanoTime() < deadline)
        error("Timed out at $stage")
    }

    @Test @Suppress("DEPRECATION") fun publicUpdateThroughConfirmation() = ChannelState.run {
        val mock = LocalHttps()
        mock.install()
        val path = "/downloads/android/"
        val currentPath = path + "current.json"
        val apkPath = path + candidate.name
        var stopped = 503
        var corrupt = false
        // Hold the successful stream until the main looper has handled the tap.
        // Even the tiny simulated patch must expose the real progress dialog.
        val allowBody = java.util.concurrent.CountDownLatch(1)
        mock.serve = { target, _ ->
            // Public delivery must work both before and after an old grant expires.
            if (stopped != 0) LocalHttps.Reply(stopped)
            else when (target) {
                currentPath -> LocalHttps.Reply(200,length=manifest.length()) { manifest.inputStream() }
                apkPath -> LocalHttps.Reply(200,"application/vnd.android.package-archive",candidate.length()) {
                    if (corrupt) byteArrayOf(0,1,2).inputStream() else {
                        check(allowBody.await(60, TimeUnit.SECONDS))
                        candidate.inputStream()
                    }
                }
                else -> error("Unexpected path")
            }
        }
        Robolectric.buildActivity(MainActivity::class.java).setup().use { controller ->
            val activity = controller.get()
            val pm = activity.packageManager
            val system = shadowOf(pm)
            val installed = system.getInternalMutablePackageInfo(activity.packageName)
            installed.signingInfo = signers()
            installed.longVersionCode = installedCode.toLong()
            assertTrue(installedCode in 9..13)
            val old = InstalledVersion.current(pm)
            val info = UpdateInfo.parse(feed,old)!!
            assertEquals(installedCode.toLong(),old.code)
            assertEquals(if (installedCode == 13) 14L else 13L,info.identity.code)
            val visible = if (installedCode >= 12) version else "$version（第 $code 版）"
            assertEquals(visible, info.label)
            assertEquals(old.certificate,info.identity.certificate)
            assertEquals(candidate.name,info.fileName)
            val partial = File(activity.cacheDir,"incoming-upgrade.apk")
            val accepted = File(activity.cacheDir,"verified-updates/upgrade.apk")
            val client = AppUpdates(activity)
            client.foreground()
            client.checkForUpdate()
            val outage = if (installedCode < 11) "入口暂未开放" else "更新服务暂时不可用"
            waitFor("temporary outage") { ShadowToast.getTextOfLatestToast()?.contains(outage) == true }
            assertEquals(listOf(currentPath),mock.paths.toList())
            assertFalse(accepted.exists())
            client.destroy()
            CookieManager.getInstance().setCookie(Portal.SITE+"/","__Host-snow_session=sns1_"+"f".repeat(43)+"; Path=/; Secure")
            for (status in listOf(301,302,401,403,404,503)) {
                stopped = status
                val res = runCatching { PhoneRequest(activity).update { it.readBytes() } }.exceptionOrNull()
                assertEquals(status,(res as? StatusFailure)?.status)
            }
            stopped = 0
            for ((field,bad) in mapOf("package" to "wrong","signer_sha256" to "f".repeat(64),
                "debuggable" to true,"sha256" to "invalid","apk_bytes" to -1)) {
                assertTrue(runCatching { UpdateInfo.parse(JSONObject(feed.toString()).put(field,bad),old) }.isFailure)
            }
            assertNull(UpdateInfo.parse(JSONObject(feed.toString()).put("code",installedCode),old))
            assertNull(UpdateInfo.parse(JSONObject(feed.toString()).put("code",7),old))
            assertNull(UpdateInfo.parse(feed,info.identity))
            for (bytes in listOf(byteArrayOf(1),byteArrayOf(1,2),byteArrayOf(1,2,3))) {
                assertTrue(runCatching {
                    UpdateInfo.copy(bytes.inputStream(),partial,info.copy(bytes=2)) {}
                }.isFailure)
            }
            partial.delete()
            for (bad in listOf(next().apply { packageName="other" },next().apply { longVersionCode=9 },
                next().apply { signingInfo=signers(byteArrayOf(1,2,3)) },next().apply { versionName="3.0.0" },
                next().apply { applicationInfo!!.flags=ApplicationInfo.FLAG_DEBUGGABLE },
                next().apply { applicationInfo!!.flags=ApplicationInfo.FLAG_TEST_ONLY })) {
                system.setPackageArchiveInfo(candidate.path,bad)
                assertTrue(runCatching { UpdateInfo.inspect(pm,candidate,info.sha,info) }.isFailure)
            }
            system.setPackageArchiveInfo(partial.path,next())
            system.setCanRequestPackageInstalls(false)
            // First complete transfer with no pairing, then repeat with stale encrypted state.
            val rejected = AppUpdates(activity)
            rejected.foreground()
            corrupt = true
            rejected.checkForUpdate()
            waitFor("corruption offer") { latest.getButton(DialogInterface.BUTTON_POSITIVE)?.text == "下载" }
            latest.getButton(DialogInterface.BUTTON_POSITIVE).performClick()
            waitFor("corruption rejected") {
                ShadowToast.getTextOfLatestToast()?.contains("无法验证此安装包") == true
            }
            assertFalse(accepted.exists())
            assertFalse(partial.exists())
            assertNull(shadowOf(activity).peekNextStartedActivity())
            rejected.destroy()
            corrupt = false
            val stale = System.getenv("SNOW_OLD_GATE") == "stale"
            if (stale) ChannelState.expired(mock, activity)
            mock.paths.clear()
            val phone = InstalledApp(activity)
            phone.foreground()
            try {
                phone.options()
                val settings = shadowOf(latest).title.toString()
                if (installedCode == 12) assertEquals("小吉终端 2.0.0", settings)
                if (installedCode == 13) assertEquals("小吉终端 2.1.0", settings)
                val list = latest.listView
                val row = (0 until list.count).single { list.adapter.getItem(it) == "检查应用更新" }
                list.performItemClick(list.adapter.getView(row,null,list),row,list.adapter.getItemId(row))
                waitFor("download offer") { latest.getButton(DialogInterface.BUTTON_POSITIVE)?.text == "下载" }
                assertFalse(accepted.exists())
                assertFalse(mock.paths.contains(apkPath))
                val offer = shadowOf(latest).message.toString()
                assertEquals(visible, offer.substringBefore("，约 "))
                latest.getButton(DialogInterface.BUTTON_POSITIVE).performClick()
                val progress = try {
                    shadowOf(android.os.Looper.getMainLooper()).idle()
                    shadowOf(latest).title.toString().also { assertEquals("下载 $visible", it) }
                } finally { allowBody.countDown() }
                waitFor("verified install prompt") { latest.getButton(DialogInterface.BUTTON_POSITIVE)?.text == "继续安装" }
                val confirmation = shadowOf(latest).message.toString()
                assertEquals("已验证小吉终端 $visible 的签名。", confirmation.lineSequence().first())
                assertEquals(candidate.length(),accepted.length())
                assertFalse(partial.exists())
                assertEquals(listOf(currentPath,apkPath),mock.paths.takeLast(2))
                assertNull(shadowOf(activity).peekNextStartedActivity())
                latest.getButton(DialogInterface.BUTTON_POSITIVE).performClick()
                shadowOf(android.os.Looper.getMainLooper()).idle()
                val permission = shadowOf(activity).nextStartedActivity
                assertEquals(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,permission.action)
                assertEquals("package:" + activity.packageName,permission.dataString)
                phone.background()
                system.setCanRequestPackageInstalls(true)
                assertTrue(pm.canRequestPackageInstalls())
                androidPathSemantics(activity,accepted)
                assertEquals("content",androidx.core.content.FileProvider.getUriForFile(
                    activity,activity.packageName+".exports",accepted).scheme)
                phone.foreground()
                shadowOf(android.os.Looper.getMainLooper()).idle()
                val install = checkNotNull(shadowOf(activity).nextStartedActivity) { "Installer intent unavailable" }
                assertEquals(Intent.ACTION_VIEW,install.action)
                assertEquals("application/vnd.android.package-archive",install.type)
                assertEquals("content",install.data?.scheme)
                assertEquals(activity.packageName+".exports",install.data?.authority)
                assertEquals("/updates/upgrade.apk",install.data?.path)
                assertTrue(install.flags and Intent.FLAG_GRANT_READ_URI_PERMISSION != 0)
                assertEquals(stale,ChannelState.hasState(activity))
                File(root,"confirmation.json").writeText(JSONObject().put("from",installedCode).put("to",code).put("legacy_gate",stale)
                    .put("settings",settings).put("offer",offer).put("download",progress).put("confirmation",confirmation)
                    .put("synthetic_target",installedCode == 13)
                    .put("sha256",info.sha).put("apk_bytes",info.bytes).put("feed_path",currentPath).put("apk_path",apkPath)
                    .put("transport","in-process HTTPS mapping").put("os","Robolectric PackageManager shadow")
                    .put("android_file_separators", File.separatorChar == '\\')
                    .put("corrupt_download_cleaned",true).put("replay_denied",true)
                    .put("identity_and_flags_rejected",6).put("unsolicited_installer_intents",0)
                    .put("outage_handled",true).put("redirect_denied",true).put("installer_intent_after_user_confirmation",true)
                    .put("installation_executed",false).toString(2))
            } finally { phone.destroy() }
        }
    }
}
