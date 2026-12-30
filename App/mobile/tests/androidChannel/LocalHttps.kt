package com.projectsnow.mobile

import java.io.ByteArrayInputStream
import java.io.InputStream
import java.net.URL
import java.net.URLConnection
import java.net.URLStreamHandler
import java.security.cert.Certificate
import javax.net.ssl.HttpsURLConnection

/** Run only in a dedicated, disposable Gradle test JVM. An in-process URL
 * handler never creates a socket, changes trust on the host or uses a device. */
internal class LocalHttps : URLStreamHandler() {
    var gate = ""
    var login = ""
    var serve: (String,Boolean) -> Reply = { _, _ -> Reply(503) }
    val paths: MutableList<String> = java.util.Collections.synchronizedList(mutableListOf())
    data class Reply(val code: Int, val type: String = "application/json", val length: Long = -1,
                     val stream: () -> InputStream = { ByteArrayInputStream(byteArrayOf()) })

    fun install() {
        URL.setURLStreamHandlerFactory { scheme -> if (scheme == "https") this else null }
    }

    override fun openConnection(url: URL): URLConnection {
        check(url.toString() == Portal.SITE + url.file && Policy.local(url.toString()))
        return object : HttpsURLConnection(url) {
            private var cookies = ""
            override fun setRequestProperty(name: String, value: String) {
                if (name == "Cookie") cookies = value
                super.setRequestProperty(name,value)
            }
            private val response by lazy {
                check(!instanceFollowRedirects && !useCaches && requestMethod == "GET")
                check(getRequestProperty("Cache-Control") == "no-store")
                val account = url.path.startsWith("/public/v2/")
                val expected = listOf(if (account) login else "", gate).filter { it.isNotEmpty() }
                check(cookies == expected.joinToString("; "))
                check((getRequestProperty("X-Snow-Record-Session") != null) == url.path.endsWith("/records"))
                paths.add(url.path)
                serve(url.file,cookies.isNotEmpty())
            }
            override fun connect() {}
            override fun disconnect() {}
            override fun usingProxy() = false
            override fun getResponseCode() = response.code
            override fun getContentLengthLong() = response.length
            override fun getContentType() = response.type
            override fun getInputStream() = response.stream()
            override fun getServerCertificates(): Array<Certificate> = emptyArray()
            override fun getLocalCertificates(): Array<Certificate> = emptyArray()
            override fun getCipherSuite() = "fixture"
        }
    }
}
