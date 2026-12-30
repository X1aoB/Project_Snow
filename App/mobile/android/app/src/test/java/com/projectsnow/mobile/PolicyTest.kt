package com.projectsnow.mobile

import org.junit.Assert.*
import org.junit.Test

class PolicyTest {
    @Test fun pickerAllowsOneDeclaredImageOrAnExistingBackupOnly() {
        val photos = arrayOf("image/png", "image/jpeg", "image/webp")
        assertEquals(DocumentChoice.PHOTO, DocumentChoice.select(photos, 0, false))
        assertEquals(DocumentChoice.PHOTO, DocumentChoice.select(arrayOf(photos.joinToString(", ")), 0, false))
        assertEquals(DocumentChoice.BACKUP, DocumentChoice.select(arrayOf(".json,.snow,application/json"), 0, false))
        for (bad in listOf(emptyArray(), arrayOf("image/*"), arrayOf("image/gif"), photos + "text/plain",
            arrayOf("*/*"), arrayOf("application/vnd.android.package-archive"))) {
            assertNull(DocumentChoice.select(bad, 0, false))
        }
        assertNull(DocumentChoice.select(photos, 1, false))
        assertNull(DocumentChoice.select(photos, 0, true))
        assertTrue(DocumentChoice.within(6000, 4000))
        assertTrue(DocumentChoice.within(8192, 1))
        assertFalse(DocumentChoice.within(8193, 1))
        assertFalse(DocumentChoice.within(6000, 4001))
        assertFalse(DocumentChoice.within(Int.MAX_VALUE, Int.MAX_VALUE))
    }

    @Test fun encryptedExportKeepsItsExtensionAndOnlyAllowsTheEnvelopeOverhead() {
        assertEquals("档案.snow", Policy.filename("档案.SNOW", Policy.SEALED))
        assertEquals(Policy.MAX_FILE + 51, Policy.limit(Policy.SEALED))
        assertEquals(Policy.MAX_FILE, Policy.limit("application/json"))
        assertThrows(IllegalArgumentException::class.java) { Policy.filename("档案.bin", Policy.SEALED) }
    }

    @Test fun notificationExtrasAreAnonymousReceiptsOnly() {
        val ticket = "ad4fd6d4-98cf-42ea-ae77-c678fed03648"
        assertEquals(ticket, Policy.ticket(ticket))
        for (bad in listOf(null, "", "meeting", "abc()", ticket + " ")) assertEquals("", Policy.ticket(bad))
    }

    @Test fun onlyTheDedicatedOriginCanServeTheApp() {
        for (suffix in listOf("", "/", "/#chat", "/index.html", "/privacy/", "/privacy/index.html")) {
            assertTrue(Policy.local(Policy.ORIGIN + suffix, true))
        }
        assertTrue(Policy.local(Policy.ORIGIN + "/public/v1/config"))
        for (path in listOf("/public/v1/config", "/%2e%2e/", "/privacy/../", "/other")) {
            assertFalse(Policy.local(Policy.ORIGIN + path, true))
        }
        for (url in listOf("http://localhost:8917/", "http://localhost:8916.evil.test/",
            "http://localhost:8916@external.test/", "http://user@localhost:8916/",
            "https://localhost:8916", "javascript:alert(1)", "data:text/html,hi", "file:///private",
            "content://test", "about:blank", "bad input")) assertFalse(Policy.local(url))
    }

    @Test fun onlyNormalHttpsLinksMayLeaveThroughTheSystemBrowser() {
        assertTrue(Policy.external("https://example.test/path#x"))
        for (s in listOf("https://user@example.test/", "https:missing", "custom://example.test",
            "http://example.test/", "intent://example.test/", "javascript:alert(1)", "//example.test")) {
            assertFalse(Policy.external(s))
        }
    }

    @Test fun serversCannotBeSwitchedByPageOrIntent() {
        val origins = mapOf("debug" to "http://localhost:8916", "usb" to "https://localhost:8926",
            "online" to "https://snow.xiaob.dev", "release" to "https://snow.xiaob.dev")
        assertEquals(origins.getValue(BuildConfig.BUILD_TYPE), Policy.ORIGIN)
        for (origin in origins.values) {
            assertEquals(origin == Policy.ORIGIN, Policy.local(origin + "/", true))
            assertEquals(origin == Policy.ORIGIN, Policy.local(origin + "/public/v2/account"))
        }
        assertEquals(BuildConfig.BUILD_TYPE == "debug", BuildConfig.DEBUG)
        for (bad in listOf("https://localhost:8916", "http://localhost:8926", "https://snow.xiaob.dev.evil.test",
                "https://snow.xiaob.dev@other.example", "https://other.example@snow.xiaob.dev",
                "http://snow.xiaob.dev", "https://snow.xiaob.dev:8443")) {
            assertFalse(Policy.local(bad))
        }
    }

    @Test fun challengeNeverGetsTheBridgeOrTopLevelRenderer() {
        val service = "https://challenges.cloudflare.com/turnstile/v0/api.js"
        assertEquals(BuildConfig.BUILD_TYPE in setOf("online", "release"), Policy.challenge(service))
        assertFalse(Policy.local(service))
        assertFalse(Policy.local(service, true))
        assertFalse(Policy.challenge("https://challenges.cloudflare.com.evil.test/setup"))
        assertFalse(Policy.challenge("https://user@challenges.cloudflare.com/"))
        assertFalse(Policy.challenge("http://challenges.cloudflare.com/"))
        assertFalse(Policy.challenge("https://other.example/"))
    }

    @Test fun untrustedNamesCannotChooseTheDirectoryOrExtension() {
        assertEquals("小吉终端.txt", Policy.filename("    .js", "text/plain"))
        assertEquals("记录 2.json", Policy.filename("记录 2.jpeg", "application/json"))
        val name = Policy.filename("../../a\\b\n.exe", "image/png")
        assertFalse('/' in name || '\\' in name || '\n' in name)
        assertEquals("png", name.substringAfter('.'))
        assertTrue(Policy.filename("x".repeat(1000), "text/plain").length <= 64)
        assertThrows(IllegalStateException::class.java) { Policy.filename("test", "text/html") }
    }
}
