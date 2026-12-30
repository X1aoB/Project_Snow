package com.projectsnow.mobile

import java.io.File
import java.time.Instant
import java.time.ZoneId
import org.junit.Assert.*
import org.junit.Test

class DevicePolicyTest {
    @Test fun officialReaderIsSeparateAndStrictlyGestureAndPathBound() {
        val source = Portal.SITE + "/official/"
        assertTrue(OfficialPage.intentional(source,"GET",true,true,false))
        assertFalse(OfficialPage.intentional(source,"GET",false,true,false))
        assertFalse(OfficialPage.intentional(source,"GET",true,false,false))
        assertFalse(OfficialPage.intentional(source,"GET",true,true,true))
        assertFalse(OfficialPage.intentional(source,"POST",true,true,false))
        assertEquals(30,OfficialPage.files.size)
        assertEquals("text/javascript",OfficialPage.files["/official/media/stage/controller.mjs"])
        assertEquals("application/json",OfficialPage.files["/official/media/stage/fenny.json"])
        assertEquals("image/webp",OfficialPage.files["/official/media/screens/android-chat.webp"])
        val virtual = OfficialPage.ENTRY.removeSuffix("/official/")
        assertFalse(Policy.local(virtual))
        assertFalse(HomePage.accepts(source))
        assertFalse(HomePage.accepts(OfficialPage.ENTRY))
        for (path in OfficialPage.files.keys) {
            assertEquals(path,OfficialPage.resource(virtual + path,"GET",path == "/official/"))
            assertNull(OfficialPage.resource(virtual + path,"GET",path != "/official/"))
            assertNull(OfficialPage.resource(virtual + path,"POST",false))
            assertNull(OfficialPage.resource(Portal.SITE + path,"GET",false))
        }
        for (path in listOf("/", "/official", "/official/../", "/official/%2e%2e/", "/official/main.js?q=1",
            "/official/?ticket=fake", "/official/#home", "/downloads/android/current.json", "/public/v2/account")) {
            assertFalse(OfficialPage.intentional(Portal.SITE + path,"GET",true,true,false))
            assertNull(OfficialPage.resource(virtual + path,"GET",false))
        }
        assertFalse(OfficialPage.intentional(Portal.SITE + ".invalid/official/","GET",true,true,false))
        assertTrue(OfficialPage.internalAnchor(OfficialPage.ENTRY + "#gallery","GET",true,false))
    }

    @Test fun onlyConsecutiveUnhandledHomeGesturesMayExitWithinTheWindow() {
        val gate = HomeExit()
        assertFalse(gate.unhandled(100))
        assertTrue(gate.unhandled(2099))
        assertFalse(gate.unhandled(2100))
        assertFalse(gate.unhandled(4100))
        val before = gate.visit
        gate.reset() // site consumed the return, left home, lost focus or paused
        assertNotEquals(before, gate.visit)
        assertFalse(gate.unhandled(4101))
        assertFalse(gate.unhandled(4000))
        assertTrue(gate.unhandled(4070))
    }

    private fun ms(at: String) = Instant.parse(at).toEpochMilli()

    @Test fun honorsLocalTimeOnEveryDeliveryAndAcrossMidnight() {
        val hours = QuietTime(start = "22:30", end = "07:00")
        val utc = ZoneId.of("UTC")
        val shanghai = ZoneId.of("Asia/Shanghai")
        val at = ms("2026-12-16T16:30:00Z")
        assertFalse(hours.includes(at, utc))
        assertTrue(hours.includes(at, shanghai))
        assertTrue(hours.includes(ms("2026-12-16T14:30:00Z"), shanghai))
        assertFalse(hours.includes(ms("2026-12-16T23:00:00Z"), shanghai))
        assertTrue(hours.copy(zone = "Asia/Shanghai").includes(at, utc))
        assertFalse(hours.copy(zone = "Unknown/Zone").includes(at, utc))
        assertFalse(hours.copy(enabled = false).includes(at, shanghai))
        assertTrue(QuietTime(start = "xx", end = "77").includes(at, shanghai))
    }

    @Test fun daylightClockUsesEachActualInstant() {
        val hours = QuietTime(start = "01:00", end = "02:00", zone = "America/New_York")
        assertTrue(hours.includes(ms("2026-11-01T05:30:00Z")))
        assertTrue(hours.includes(ms("2026-11-01T06:30:00Z")))
        assertFalse(hours.includes(ms("2026-11-01T07:00:00Z")))
        assertFalse(hours.includes(ms("2026-03-08T07:00:00Z")))
    }

    @Test fun onlyNewWellFormedDeliveriesAndIncreasingCursorsAreEligible() {
        val now = ms("2026-12-16T11:22:33Z")
        val msg = Arrival("thread", "char1", "char1", "receipt:0", now)
        assertTrue(msg.valid(now, now))
        assertFalse(msg.copy(muted = true).valid(now, now))
        assertFalse(msg.copy(sender = "char2").valid(now, now))
        assertTrue(msg.copy(kind = "group", sender = "char2").valid(now, now))
        assertFalse(msg.copy(room = "../user").valid(now, now))
        assertFalse(msg.copy(at = now - 1).valid(now, now))
        assertFalse(msg.copy(at = now - 7 * 3600000).valid(0, now))
        assertFalse(msg.copy(at = now + 150000).valid(now, now))
        assertNotEquals(msg.fingerprint, msg.copy(kind = "group").fingerprint)
        assertEquals("胧嫣", Arrival.name("\n 胧\u202e嫣\t "))
        assertFalse(Arrival.watermark("123456789abc.4&force=1"))
        assertFalse(Arrival.watermark("123456789abc.9999999999999999999"))
        assertFalse(Arrival.newer("123456789abc.8", "123456789abc.10"))
        assertTrue(Arrival.newer("123456789abc.10", "123456789abc.8"))
        assertTrue(Arrival.newer("abcd56789abc.1", "123456789abc.10"))
    }

    @Test fun restrictsNativeReadsToOneExpectedLoginCookie() {
        val synthetic = "__Host-snow_session=sns1_" + "A".repeat(43)
        assertEquals(synthetic, PhoneRequest.session("other=ignored; $synthetic; something=else"))
        assertNull(PhoneRequest.session("$synthetic; $synthetic"))
        assertNull(PhoneRequest.session("not$synthetic"))
        assertNull(PhoneRequest.session("$synthetic\r\nOther: value"))
        assertNull(PhoneRequest.session("__Host-snow-owner=ignored"))
    }

    @Test fun noDocumentsApisQueryOverridesOrUntrustedOriginsAreServed() {
        val origin = Policy.ORIGIN
        val scene = "/assets/scene-art/2026.12.03/test.webp"
        assertEquals(scene, ResidentAssets.path(origin + scene))
        val ui = "/ui/cloud.69d39499dbacce7e.js"
        assertEquals(ui, ResidentAssets.path(origin + ui))
        assertTrue(HomePage.accepts("$origin/#list"))
        assertFalse(HomePage.accepts("$origin/privacy/"))
        for (path in listOf("/", "/index.html", "/public/v2/account", "/ui/cloud.js", "/statistics/start.mjs",
            "/media/../../key.json", "/media/%2e%2e/key.json", "/media/a\\b.webp", "/media/a.html",
            "/media/a.mjs", "$scene?source=override", "$scene#x", "$ui?retry=1", "/mobile/phone.js")) {
            assertNull(path, ResidentAssets.path(origin + path))
        }
        assertNull(ResidentAssets.path(origin + ".other.test" + scene))
        assertNull(ResidentAssets.path("http://snow.xiaob.dev$scene"))
        assertNull(ResidentAssets.path("https://other.test@snow.xiaob.dev$scene"))
    }

    @Test fun upgradeRequiresHigherCodeSameSigningKeyAndExactBytes() {
        val installed = InstalledVersion("com.projectsnow.mobile", 7L, "a".repeat(64))
        val next = installed.copy(code = 8)
        assertTrue(installed.accepts(next))
        assertFalse(installed.accepts(installed))
        assertFalse(next.accepts(installed))
        assertFalse(next.accepts(next))
        assertTrue(next.accepts(next.copy(code = 9)))
        assertFalse(installed.accepts(next.copy(product = "com.projectsnow.mobile.usb")))
        assertFalse(installed.accepts(next.copy(certificate = "b".repeat(64))))
        val payload = "fixture"
        val update = UpdateInfo("2.0.0", next, 7, digest(payload))
        assertEquals("Xiaoji-2.0.0-8.apk", update.fileName)
        assertEquals("2.0.0", update.label)
        val patch = update.copy(version = "2.0.1", identity = next.copy(code = 13))
        assertEquals("2.0.1", patch.label)
        assertEquals("Xiaoji-2.0.1-13.apk", patch.fileName)
        val file = File.createTempFile("incoming-", ".apk")
        try {
            assertEquals(update.sha, UpdateInfo.copy(payload.byteInputStream(), file, update) {})
            for (bad in listOf("fixture1", "fixtur", "another", "")) {
                assertTrue(runCatching { UpdateInfo.copy(bad.byteInputStream(), file, update) {} }.isFailure)
            }
        } finally { file.delete() }
    }
}
