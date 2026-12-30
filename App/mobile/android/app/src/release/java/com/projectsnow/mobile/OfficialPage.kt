package com.projectsnow.mobile

import android.app.Dialog
import android.content.ActivityNotFoundException
import android.content.Intent
import android.graphics.Color
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.view.Window
import android.webkit.CookieManager
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.LinearLayout
import android.widget.Toast
import androidx.activity.ComponentDialog
import androidx.activity.OnBackPressedCallback
import androidx.core.net.toUri
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import java.io.ByteArrayInputStream
import java.util.concurrent.Semaphore
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/** Only the approved public files are fetched from the site without cookies. The renderer uses a separate virtual origin. It cannot read the
 * game cookie jar, IndexedDB or native bridge, or choose any destination. */
internal class OfficialPage(private val activity: MainActivity) {
    private var dialog: Dialog? = null
    val showing get() = dialog?.isShowing == true
    fun dismiss() = dialog?.dismiss()

    @Suppress("SetJavaScriptEnabled")
    fun show(returned: () -> Unit, update: () -> Unit) {
        if (showing) return
        val viewer = WebView(activity)
        val surface = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
        val bar = LinearLayout(activity)
        var wantsUpdate = false
        val screen = ComponentDialog(activity, android.R.style.Theme_DeviceDefault_Light_NoActionBar)
        screen.onBackPressedDispatcher.addCallback(screen, object : OnBackPressedCallback(true) {
            private var pendingBack = false
            override fun handleOnBackPressed() {
                if (pendingBack) return
                pendingBack = true
                viewer.evaluateJavascript(CLOSE_LAYER) { consumed ->
                    pendingBack = false
                    if (screen.isShowing && consumed != "true") screen.dismiss()
                }
            }
        })
        screen.requestWindowFeature(Window.FEATURE_NO_TITLE)
        screen.window?.let { WindowCompat.setDecorFitsSystemWindows(it, false) }
        ViewCompat.setOnApplyWindowInsetsListener(surface) { view,insets ->
            val edges = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
            view.setPadding(edges.left,edges.top,edges.right,edges.bottom)
            WindowInsetsCompat.CONSUMED
        }
        dialog = screen
        fun button(label: String, action: () -> Unit) {
            val control = Button(activity).apply {
                text = label
                setOnClickListener { action() }
            }
            bar.addView(control, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
        }
        button("返回终端") { screen.dismiss() }
        // The renderer itself has no route, bridge or download handler capable
        // of starting the updater. This button is outside the page.
        button("检查应用更新") { wantsUpdate = true; screen.dismiss() }
        surface.addView(bar, MATCH_PARENT, WRAP_CONTENT)
        surface.addView(viewer, LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))
        viewer.setBackgroundColor(Color.WHITE)
        viewer.settings.apply {
            // Capability negotiation on this renderer only. It never
            // authorizes a request or changes the allowed paths.
            userAgentString += " " + CAPABILITY
            javaScriptEnabled = true
            domStorageEnabled = false
            allowFileAccess = false
            allowContentAccess = false
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            cacheMode = WebSettings.LOAD_NO_CACHE
            setSupportMultipleWindows(false)
            javaScriptCanOpenWindowsAutomatically = false
        }
        CookieManager.getInstance().setAcceptThirdPartyCookies(viewer, false)
        val budget = ResourceBudget()
        viewer.setDownloadListener { _, _, _, _, _ -> }
        viewer.webViewClient = object : WebViewClient() {
            override fun onRenderProcessGone(view: WebView, detail: android.webkit.RenderProcessGoneDetail): Boolean {
                screen.dismiss()
                return true
            }
            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse {
                val path = resource(request.url.toString(), request.method, request.isForMainFrame)
                if (path != null) {
                    val mime = files.getValue(path)
                    val data = budget.open { PhoneRequest(activity.applicationContext).official(path) }
                    val text = mime.startsWith("text/") || mime == "application/json"
                    if (data != null) return WebResourceResponse(mime, if (text) "UTF-8" else null,
                        200, "OK", headers, data)
                }
                val message = if (request.isForMainFrame) "暂时无法载入官网，请检查网络后重试。" else ""
                return WebResourceResponse("text/plain","UTF-8",403,"Unavailable",headers,message.byteInputStream())
            }

            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                val url = request.url.toString()
                // The film never loads in this isolated renderer. Only an explicit tap on
                // the exact public anchor may open a browser, without cookies or extras.
                if (view === viewer && screen.isShowing &&
                    intentional(url, request.method, request.isForMainFrame, request.hasGesture(), request.isRedirect,
                        setOf(TRAILER))) {
                    val browser = Intent(Intent.ACTION_VIEW, TRAILER.toUri()).addCategory(Intent.CATEGORY_BROWSABLE)
                    try {
                        activity.startActivity(browser)
                    } catch (_: ActivityNotFoundException) {
                        Toast.makeText(activity, "请安装浏览器后再打开官网宣传片。", Toast.LENGTH_LONG).show()
                    } catch (_: SecurityException) {
                        Toast.makeText(activity, "系统未允许打开浏览器，请在官网观看宣传片。", Toast.LENGTH_LONG).show()
                    }
                    return true
                }
                if (intentional(url, request.method, request.isForMainFrame, request.hasGesture(), request.isRedirect,
                        setOf("$ORIGIN/", "$ORIGIN/#home"))) screen.dismiss()
                return !internalAnchor(url, request.method, request.isForMainFrame, request.isRedirect)
            }

            override fun onPageFinished(view: WebView, url: String) {
                if (url == ENTRY) viewer.evaluateJavascript(RETURN_LINK, null)
            }
        }
        screen.setContentView(surface)
        screen.setOnDismissListener {
            dialog = null
            surface.removeView(viewer)
            viewer.stopLoading()
            viewer.destroy()
            returned()
            if (wantsUpdate) update()
        }
        screen.show()
        screen.window?.setLayout(MATCH_PARENT, MATCH_PARENT)
        viewer.loadUrl(ENTRY)
    }

    /** Bound outstanding responses, not the lifetime transfer of a carousel.
     * WebView closes the stream on completion, replacement or cancellation. */
    internal class ResourceBudget {
        private val slots = Semaphore(8, true)
        fun open(fetch: () -> ByteArray): ByteArrayInputStream? {
            if (!runCatching { slots.tryAcquire(8, TimeUnit.SECONDS) }.getOrDefault(false)) return null
            return try {
                object : ByteArrayInputStream(fetch()) {
                    private val ended = AtomicBoolean()
                    override fun close() {
                        if (ended.compareAndSet(false, true)) slots.release()
                        super.close()
                    }
                }
            } catch (_: Exception) {
                slots.release()
                null
            }
        }
    }

    companion object {
        internal const val CAPABILITY = "XiaojiOfficialFilm/1 XiaojiOfficialStage/1"
        internal const val TRAILER = Portal.SITE + "/official/#trailer"
        private const val ORIGIN = "https://appassets.androidplatform.net"
        internal const val ENTRY = "$ORIGIN/official/"
        private val headers = mapOf(
            "Cache-Control" to "private, no-store", "Referrer-Policy" to "no-referrer",
            "X-Content-Type-Options" to "nosniff",
            "Content-Security-Policy" to "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; worker-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
        )
        val files = buildMap {
            put("/official/", "text/html")
            for (name in listOf("main", "access", "stage")) {
                put("/official/$name.css", "text/css")
                put("/official/$name.js", "text/javascript")
            }
            put("/official/media/xiaoji.png","image/png")
            for (name in listOf("mia", "summit")) put("/official/media/$name.webp","image/webp")
            for (name in listOf("web-home","web-map","web-scenery","web-poll","web-face","web-gathering","web-journal",
                "android-home","android-wardrobe","android-activities","android-chat","android-group"))
                put("/official/media/screens/$name.webp","image/webp")
            for (name in listOf("controller", "spine-webgl-3.8.95"))
                put("/official/media/stage/$name.mjs","text/javascript")
            for (name in listOf("mia","fenny","tess")) {
                put("/official/media/stage/$name.json","application/json")
                put("/official/media/stage/$name.webp","image/webp")
            }
        }

        fun resource(url: String, method: String, document: Boolean): String? {
            if (method != "GET" || !url.startsWith(ORIGIN + "/official/")) return null
            val path = url.removePrefix(ORIGIN)
            return path.takeIf { it in files && document == (url == ENTRY) }
        }
        fun intentional(url: String, method: String, document: Boolean, gesture: Boolean, redirect: Boolean,
                        targets: Set<String> = setOf(Portal.SITE + "/official/")) =
            document && method == "GET" && gesture && !redirect && url in targets

        fun internalAnchor(url: String, method: String, document: Boolean, redirect: Boolean) =
            !redirect && document && method == "GET" && url.startsWith(ENTRY + "#") &&
                url.removePrefix(ENTRY + "#") in setOf("home","play","gallery","guide","trailer")

        // Handle only a trusted web-play tap; no script interface is exposed.
        // Android download buttons retain the original WebView instructions.
        internal const val RETURN_LINK = """
            (() => {
              if (window !== top || location.href !== "https://appassets.androidplatform.net/official/") return;
              document.addEventListener("click", e => {
                if (!e.isTrusted || !e.target.closest?.("button[data-web]")) return;
                e.preventDefault();
                e.stopImmediatePropagation();
                location.assign("/");
              }, true);
            })()
        """
        internal const val CLOSE_LAYER = """
            (() => {
              const layer = [...document.querySelectorAll("dialog[open]")].pop();
              if (layer) {
                if (layer.requestClose) layer.requestClose(); else layer.close();
                return true;
              }
              if (!document.querySelector("#site-nav.open")) return false;
              document.dispatchEvent(new KeyboardEvent("keydown",{key:"Escape",bubbles:true,cancelable:true}));
              return true;
            })()
        """
    }
}
