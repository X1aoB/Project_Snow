package com.projectsnow.mobile

import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import org.json.JSONObject

/** Installed-only services have no counterpart in browser previews. */
internal interface MobileDevice {
    val viewingOfficial: Boolean
    fun official(request: WebResourceRequest): Boolean
    fun accessRejected()
    fun intercept(request: WebResourceRequest): WebResourceResponse?
    fun prepare(web: WebView)
    fun documentChanged() {}
    fun loaded(web: WebView)
    fun receive(op: String, args: JSONObject, reply: (Boolean) -> Unit): Boolean
    fun open(ticket: String, web: WebView)
    fun background()
    fun foreground()
    fun destroy()
}
