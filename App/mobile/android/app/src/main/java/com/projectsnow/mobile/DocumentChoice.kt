package com.projectsnow.mobile

import android.content.Context
import android.graphics.ImageDecoder
import android.net.Uri
import android.webkit.WebChromeClient
import java.nio.ByteBuffer

/** App-owned input elements only. The system chooser grants access to a
 * single selection. Never grant a directory, persist a URI or expose a path. */
internal enum class DocumentChoice(val types: Set<String>) {
    PHOTO(setOf("image/png", "image/jpeg", "image/webp")),
    BACKUP(setOf("application/json", "text/plain", "application/octet-stream"));

    fun accepts(context: Context, uri: Uri): Boolean {
        if (uri.scheme != "content" || uri.authority.isNullOrEmpty() || uri.userInfo != null ||
            uri.authority == context.packageName + ".exports") return false
        if (this == BACKUP) return true
        val resolver = context.contentResolver
        val mime = resolver.getType(uri) ?: return false
        if (mime !in types) return false
        // Provider length is advisory. Bound the actual read too. Decode a
        // thumbnail only after checking the header, dimensions and animation.
        val data = ByteArray(MAX_BYTES + 1)
        val size = resolver.openInputStream(uri)?.use { input ->
            var total = 0
            while (total < data.size) {
                val n = input.read(data, total, data.size - total)
                if (n < 0) break
                if (n == 0) return false
                total += n
            }
            total
        } ?: return false
        if (size !in 1..MAX_BYTES) return false
        val source = ImageDecoder.createSource(ByteBuffer.wrap(data, 0, size))
        ImageDecoder.decodeBitmap(source) { decoder, info, _ ->
            require(info.mimeType == mime && !info.isAnimated && within(info.size.width, info.size.height))
            decoder.setTargetSize(1, 1)
            decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
        }.recycle()
        return true
    }

    companion object {
        const val MAX_BYTES = 12 * 1024 * 1024
        fun within(width: Int, height: Int) = width in 1..8192 && height in 1..8192 &&
            width.toLong() * height <= 24_000_000

        fun select(accept: Array<String>, mode: Int, capture: Boolean): DocumentChoice? {
            if (mode != WebChromeClient.FileChooserParams.MODE_OPEN || capture) return null
            val requested = accept.flatMap { it.split(',') }.map { it.trim().lowercase() }.toSet()
            if (requested == PHOTO.types) return PHOTO
            // WebView may strip extension-only alternatives from accept.
            return BACKUP.takeIf { requested.isNotEmpty() &&
                requested.all { it in BACKUP.types || it in setOf(".json", ".snow") } }
        }
    }
}
