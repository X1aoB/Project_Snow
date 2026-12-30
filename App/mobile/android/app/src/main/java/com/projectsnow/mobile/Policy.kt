package com.projectsnow.mobile

import java.net.URI

internal object Policy {
    const val ORIGIN = BuildConfig.SNOW_ORIGIN
    val personal = BuildConfig.BUILD_TYPE == "release"
    val online = personal || BuildConfig.BUILD_TYPE == "online"
    private val endpoint = URI(ORIGIN)
    private val pages = setOf("", "/", "/index.html", "/privacy", "/privacy/", "/privacy/index.html")
    const val MAX_FILE = 80 * 1024 * 1024
    // Only an encrypted backup can carry the extra SNOWBK v1 header and tag.
    const val SEALED = "application/octet-stream"
    fun limit(mime: String) = MAX_FILE + if (mime == SEALED) 51 else 0
    const val MAX_MESSAGE = 96 * 1024
    const val MAX_CHUNK = 48 * 1024
    const val MAX_ALARMS = 32

    fun local(url: String, document: Boolean = false): Boolean = runCatching {
        val address = URI(url)
        address.scheme == endpoint.scheme && address.rawAuthority == endpoint.rawAuthority &&
            (!document || address.rawPath in pages)
    }.getOrDefault(false)

    // The public frontend embeds the sign-in challenge. It never gets native
    // capabilities, top-level navigation, or an exception for arbitrary hosts.
    fun challenge(url: String): Boolean = online && runCatching {
        val address = URI(url)
        address.scheme == "https" && address.rawAuthority == "challenges.cloudflare.com"
    }.getOrDefault(false)

    fun external(url: String): Boolean = runCatching {
        val address = URI(url)
        address.scheme == "https" && address.host != null && address.rawUserInfo == null
    }.getOrDefault(false)

    // The WebView generates a v4 receipt. A notification never carries a chat,
    // person or account identifier. Invalid extras can only open the inbox.
    private val receipt = Regex("[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
    fun ticket(value: String?): String = value?.takeIf { receipt.matches(it) }.orEmpty()

    fun filename(name: String, mime: String): String {
        val extension = when (mime) {
            "application/json" -> "json"
            SEALED -> {
                require(name.endsWith(".snow", ignoreCase = true))
                "snow"
            }
            "text/plain" -> "txt"
            "text/csv" -> "csv"
            "image/png" -> "png"
            else -> error("format")
        }
        val stem = name.substringBeforeLast('.').replace(Regex("[^\\p{L}\\p{N} _-]"), "_")
            .trim().take(60).ifBlank { "小吉终端" }
        return "$stem.$extension"
    }
}
