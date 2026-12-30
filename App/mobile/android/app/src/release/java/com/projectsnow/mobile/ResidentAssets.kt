package com.projectsnow.mobile

import android.content.res.AssetManager
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import java.io.ByteArrayInputStream
import java.io.IOException
import java.io.SequenceInputStream
import java.net.URI

/** APK assets are addressed by the exact, versioned URLs chosen by the live site.
 * No document, account, API, request body or arbitrary local path is served here. */
internal class ResidentAssets(private val assets: AssetManager) {
    private fun script(name: String) = assets.open(name).use { it.readBytes() }
    private val rollback by lazy { script("site-events.js") + script("site-142.js") + script("site-sync.js") }
    private val legacy by lazy { script("site-141.js") + script("site-sync.js") }

    fun response(request: WebResourceRequest, prelude: ByteArray? = null): WebResourceResponse? {
        if (request.isForMainFrame || request.method != "GET" ||
            request.requestHeaders.keys.any { it.equals("Range", ignoreCase = true) }) return null
        val path = path(request.url.toString()) ?: return null
        val mime = mimeTypes[path.substringAfterLast('.')] ?: return null
        val text = mime.startsWith("text/") || mime == "application/json" || mime == "image/svg+xml"
        return try {
            // The remote document chooses one signed entry. The new web UI
            // owns sync, invitations, audio and business back. Older deployments
            // receive only their own exact compatibility supplements.
            val extension = when (path) {
                "/app.178ff6c66ed461f7.js" -> rollback
                "/app.5de4ad2374527506.js" -> legacy
                else -> null
            }
            val file = assets.open(if (path == PHONE_STYLE) "phone.css" else "resident$path", AssetManager.ACCESS_STREAMING)
            val stream = when {
                prelude != null && path == BuildConfig.PACK_ENTRY -> SequenceInputStream(prelude.inputStream(), file)
                extension != null -> SequenceInputStream(file, ByteArrayInputStream(extension))
                else -> file
            }
            WebResourceResponse(mime, if (text) "UTF-8" else null, 200, "OK",
                mapOf("Cache-Control" to "private, no-store", "Cross-Origin-Resource-Policy" to "same-origin",
                    "X-Content-Type-Options" to "nosniff"), stream)
        } catch (_: IOException) {
            null // Future artwork, or a partial development pack. Let the site resolve it.
        }
    }

    companion object {
        private const val PHONE_STYLE = "/__snow_android/13/phone.css"
        private val mimeTypes = mapOf("webp" to "image/webp", "png" to "image/png", "ico" to "image/x-icon",
            "svg" to "image/svg+xml", "js" to "text/javascript", "mjs" to "text/javascript",
            "css" to "text/css", "txt" to "text/plain", "atlas" to "text/plain", "json" to "application/json")
        private val segments = Regex("/(?:[a-zA-Z0-9_-][a-zA-Z0-9_.-]*/)*[a-zA-Z0-9_-][a-zA-Z0-9_.-]*")
        private val script = Regex("/(?:(?:ui|privacy|modules|modules/character-stage|shared)/)?[a-zA-Z0-9_-]+\\.[a-f0-9]{16}\\.(?:js|mjs|css)")
        private val stage = Regex("/spine-stage/controllers/[a-f0-9]{64}\\.mjs")

        fun path(address: String): String? {
            if (address.length > 400 || !Policy.local(address)) return null
            val url = URI(address)
            val path = url.rawPath
            if (address == Policy.ORIGIN + PHONE_STYLE) return path
            if (url.rawQuery != null || url.rawFragment != null || !segments.matches(path) || ".." in path) return null
            return when (path.substringAfterLast('.')) {
                "js", "mjs", "css" -> path.takeIf { script.matches(it) || stage.matches(it) || it == "/spine-stage/spine-webgl-3.8.95.mjs" }
                in mimeTypes -> path.takeIf {
                    it.startsWith("/spine-stage/") || it.startsWith("/media/") || it.startsWith("/wardrobe/") ||
                        it.startsWith("/assets/") || it.startsWith("/shared/brand/")
                }
                else -> null
            }
        }
    }
}
