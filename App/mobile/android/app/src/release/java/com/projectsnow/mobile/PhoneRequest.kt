package com.projectsnow.mobile

import android.content.Context
import java.io.FilterInputStream
import java.io.InputStream
import java.io.IOException
import java.net.URL
import javax.net.ssl.HttpsURLConnection

internal class StatusFailure(val status: Int) : IOException()

/** GET only. The only endpoints outside WebView are this site's authenticated
 * record and letter readers, public update channel and the static official site. Never forward a redirect,
 * WebView cookie jar, cloud provider key or server response to another origin.
 */
internal class PhoneRequest(private val app: Context) : AccountMailSource {
    @Volatile private var stopped = false
    @Volatile private var connection: HttpsURLConnection? = null

    override fun stop() {
        stopped = true
        connection?.disconnect()
    }

    fun <T> account(cookie: String, read: (InputStream) -> T): T =
        get("/public/v2/account", 256 * 1024L, cookie = cookie, read = read)

    fun <T> records(cookie: String, session: String, cursor: String, read: (InputStream) -> T): T {
        require(Arrival.watermark(cursor) && Policy.ticket(session).isNotEmpty())
        return get("/public/v2/records?cursor=$cursor", 8 * 1024 * 1024L, cookie, session, read = read)
    }

    override fun mailSession(cookie: String, owner: String) =
        account(cookie) { RecordAlerts.session(it, owner, requiresCloud = false) }

    override fun background(cookie: String, session: String) =
        get(BACKGROUND, 16 * 1024L, cookie, session, read = AccountMail::permission)

    override fun letters(cookie: String, session: String, after: Long): LetterBatch {
        require(after >= 0L)
        return get(INBOX + after, 4L * 1024 * 1024, cookie, session) { AccountMail.read(it, after) }
    }

    fun <T> update(read: (InputStream) -> T) = get("/downloads/android/current.json", 16384L, read = read)

    fun <T> apk(candidate: UpdateInfo, read: (InputStream) -> T) =
        get("/downloads/android/" + candidate.fileName, candidate.bytes, read = read)

    fun official(path: String): ByteArray {
        val mime = checkNotNull(OfficialPage.files[path])
        return get(path, 4L * 1024 * 1024, mime = mime) { it.readBytes() }
    }

    private fun <T> get(
        path: String, max: Long, cookie: String = "", session: String = "", mime: String = "application/json",
        read: (InputStream) -> T
    ): T {
        check(!stopped && Policy.personal && Portal.SITE == Policy.ORIGIN)
        // Only these fixed, read-only endpoints may carry the user's login.
        val account = path == "/public/v2/account"
        val records = path.startsWith("/public/v2/records?cursor=")
        val letters = path == BACKGROUND || path.startsWith(INBOX)
        require(if (account || records || letters) login.matches(cookie) else cookie.isEmpty())
        require(if (records || letters) Policy.ticket(session).isNotEmpty() else session.isEmpty())
        val url = URL(Portal.SITE + path)
        check(Policy.local(url.toString()))
        val link = url.openConnection() as HttpsURLConnection
        connection = link
        try {
            check(!stopped)
            link.instanceFollowRedirects = false
            link.connectTimeout = 8000
            link.readTimeout = if (path.endsWith(".apk")) 30000 else 12000
            link.useCaches = false
            link.setRequestProperty("Cache-Control", "no-store")
            if (cookie.isNotEmpty()) link.setRequestProperty("Cookie", cookie)
            if (session.isNotEmpty()) link.setRequestProperty("X-Snow-Record-Session", session)
            if (path == BACKGROUND) {
                val zone = java.time.ZoneId.systemDefault().id
                link.setRequestProperty("X-Snow-Phone-Letters", "1")
                link.setRequestProperty("X-Snow-Time-Zone", zone.takeIf { zoneName.matches(it) } ?: "UTC")
            }
            val status = link.responseCode
            if (status != 200) throw StatusFailure(status)
            if (link.contentLengthLong > max) throw IOException()
            if (!path.endsWith(".apk") && link.contentType?.substringBefore(';')?.trim() != mime)
                throw StatusFailure(404)
            return link.inputStream.use { stream ->
                read(object : FilterInputStream(stream) {
                    private var remaining = max
                    private fun count(bytes: Int) {
                        remaining -= bytes
                        if (remaining < 0 || stopped || Thread.currentThread().isInterrupted) throw IOException()
                    }
                    override fun read(): Int = super.read().also { if (it >= 0) count(1) }
                    override fun read(buffer: ByteArray, off: Int, len: Int): Int =
                        super.read(buffer, off, len).also { if (it > 0) count(it) }
                })
            }
        } finally {
            link.disconnect()
            connection = null
        }
    }

    companion object {
        private const val BACKGROUND = "/public/v2/letters/background"
        private const val INBOX = "/public/v2/letters/inbox?after="
        private val zoneName = Regex("[a-zA-Z0-9_+/-]{1,80}")
        private val login = Regex("__Host-snow_session=sns1_[A-Za-z0-9_-]{43}")
        fun session(cookies: String?): String? =
            cookies?.split(';')?.map { it.trim() }?.singleOrNull { login.matches(it) }
    }
}
