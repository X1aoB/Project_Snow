package com.projectsnow.mobile

import android.annotation.SuppressLint
import android.content.Context
import android.webkit.CookieManager
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import java.lang.ref.WeakReference
import java.util.UUID
import java.util.concurrent.Executors
import org.json.JSONObject

/** A single document owns the storage writer. Never start a competing
 * renderer while an activity exists, even if that page is not ready. */
internal class LetterPage(val view: WebView, val cold: Boolean = false) {
    val handoff = LetterHandoff()
    private var attempt = 0
    var access = LetterAccess()
        private set
    private val key = UUID.randomUUID().toString()
    private data class Decision(val nonce: String, val scope: String, val prior: String?, val until: Long)
    private var decision: Decision? = null
    private var closeSent: String? = null
    private val app = view.context.applicationContext
    private val schedule = LetterSchedule(app)
    private val inbox = PhoneInbox(app)
    @Volatile private var allowSubmission = false
    var ready = false
        private set
    var session: String? = null
        private set
    var offered: LetterPlan? = null
        private set
    val script by lazy {
        app.assets.open("letter.js").bufferedReader().use { it.readText() }
            .replace("__LETTER_CHALLENGE__", key)
            .replace("__LETTER_MODE__", if (cold) "cold" else "live")
    }

    // Old WebViews can discover capability flags during module setup. The
    // per-view challenge must never be present in a fetchable resource. The
    // real bridge always arrives through a native JavaScript evaluation.
    fun prelude() = """
        if(window===top && location.origin==='${Policy.ORIGIN}' &&
           ['/', '/index.html'].includes(location.pathname) && !location.search &&
           window.SnowNative?.postMessage && !window.SnowPhone) {
          Object.defineProperty(window,'SnowPhone',{configurable:true,value:Object.freeze({
            pendingBridge:true,letterWorker:$cold,accountLetters:true,localLetterConsent:true,letterAllowed:()=>false
          })});
        }
    """.trimIndent().plus("\n").toByteArray()

    fun trusted() = HomePage.accepts(view.url.orEmpty())

    fun acceptsMessage(args: JSONObject): Boolean {
        // Messages emitted while a frozen WebView catches up must not turn
        // a stopped, timed out or revoked check into a fresh alert. Genuine
        // foreground letters have their own ids, not reserved by Android.
        if (!args.has("letterPlanId")) return !cold || LetterRun.canDeliver(this)
        val id = args.opt("letterPlanId") as? String ?: return false
        if (args.optString("kind") != "thread" ||
            runCatching { UUID.fromString(id).toString() }.getOrNull() != id) return false
        if (!cold && !schedule.reserved(id)) return true
        return LetterRun.canDeliver(this,id)
    }
    fun reset() {
        ready = false
        decision = null
        closeSent = null
        attempt++
        handoff.clear()
        access = LetterAccess()
        offered = null
        session = null
        if (LetterRun.uses(this)) LetterRun.cancel()
    }

    fun confirmScope() {
        val current = InvitationClock(app).scope()
        // The first scope binds a cold view owned by the active run. Only
        // a change to a previously bound session invalidates that run.
        if (session != null && current != session) reset()
        session = current
        if (schedule.enabled && current != schedule.scope) schedule.clear()
    }

    /** Request a fee sheet inside this trusted page. No model, provider,
     * host name, receipt or credential crosses the native bridge. */
    fun askLocal(unavailable: () -> Unit) {
        val owner = session
        if (cold || !ready || !trusted() || owner == null || owner != InvitationClock(app).scope() ||
            schedule.enabled || AccountLetterSchedule(app).enabled || !MessageJob.visible) return unavailable()
        val request = Decision(UUID.randomUUID().toString(), owner, access.localGrant,
            android.os.SystemClock.elapsedRealtime() + 300000L)
        decision = request
        view.evaluateJavascript("window.SnowPhone?.confirmLocalLetter?.('$key','${request.nonce}')") {
            if (it != "true" && decision == request) {
                decision = null
                unavailable()
            }
        }
    }

    fun forgetLocal(close: LetterSchedule.CloseRequest? = null) {
        decision = null
        if (cold || !trusted()) return
        if (close == null) {
            view.evaluateJavascript("window.SnowPhone?.forgetLocalLetter?.('$key')", null)
            return
        }
        if (session != close.scope || !schedule.closeMatches(access) || closeSent == close.op) return
        closeSent = close.op
        val keyArg = JSONObject.quote(key)
        val scopeArg = JSONObject.quote(close.scope)
        val bindingArg = JSONObject.quote(close.binding)
        val opArg = JSONObject.quote(close.op)
        view.evaluateJavascript(
            "window.SnowPhone?.forgetLocalLetter?.($keyArg,$scopeArg,$bindingArg,$opArg)") {
            if (it != "true" && closeSent == close.op) closeSent = null
        }
    }

    /** Reconcile an explicit close only after this page has proved the same
     * session and local alias. A different session or alias cannot revoke it. */
    fun reconcileClose() {
        val close = schedule.closePending ?: return
        if (cold || !ready || !trusted() || session != close.scope ||
            !schedule.closeMatches(access)) return
        forgetLocal(close)
    }

    fun acceptLocal(args: JSONObject): String? {
        val request = decision ?: return null
        if (args.opt("v") != 1 || args.opt("nonce") != request.nonce) return null
        decision = null
        if (cold || !ready || !trusted() || !MessageJob.visible || request.scope != session ||
            request.scope != InvitationClock(app).scope() || android.os.SystemClock.elapsedRealtime() > request.until ||
            schedule.enabled || AccountLetterSchedule(app).enabled) return "unavailable"
        if (args.length() == 3 && args.opt("status") == "cancelled") return "cancelled"
        val plan = offered
        if (args.length() != 6 || args.opt("status") != "approved" || plan == null ||
            plan != LetterPlan.parse(args) || access.localGrant == null || access.localGrant == request.prior ||
            args.opt("localGrant") != access.localGrant) return "unavailable"
        return if (schedule.enable(request.scope, plan, access = access, separate = true)) "approved" else "unavailable"
    }

    /** onStop only. An accepted event is not evidence that the writer left. */
    fun leave() {
        if (decision != null) forgetLocal()
        val plan = schedule.next ?: return
        val owner = session ?: return
        if (cold || !ready || MessageJob.visible || LetterRun.running || offered != plan ||
            !trusted() || owner != schedule.scope || !schedule.validScope() || !handoff.request(owner, plan)) return
        val token = ++attempt
        view.evaluateJavascript("window.SnowPhone?.handoffLetter?.('$key','${plan.id}',${plan.at})") {
            if (it != "true" && token == attempt && handoff.waiting) {
                handoff.clear()
                LetterRun.documentReady(this)
            }
        }
    }

    fun returned() {
        attempt++
        if (!handoff.requested) return
        handoff.clear()
        if (trusted()) view.evaluateJavascript("window.SnowPhone?.returnLetter?.('$key')", null)
    }

    fun receive(op: String, args: JSONObject): Boolean {
        if (!trusted() || session == null || session != InvitationClock(app).scope()) return false
        when (op) {
            "phoneLetterReady" -> {
                if (args.length() != 1 || args.opt("v") != 1) return false
                ready = true
                reconcileClose()
                if (!cold || offered != null) LetterRun.documentReady(this)
            }
            "phoneLetterPlan" -> {
                val plan = LetterPlan.parse(args) ?: return false
                val current = LetterAccess.parse(args) ?: return false
                val now = System.currentTimeMillis()
                if (!plan.cancelled && !plan.allowedWindow(now, current.localGrant != null)) return false
                if (!cold && handoff.requested && !handoff.waiting && !plan.cancelled) return false
                offered = plan.takeUnless { it.cancelled }
                access = current
                reconcileClose()
                if (AccountLetterSchedule(app).enabled) return plan.cancelled
                if (schedule.enabled && (!plan.cancelled && !schedule.matches(current) ||
                    plan.cancelled && schedule.local && current.reason in setOf("line", "disabled", "expired", "consent", "login"))) {
                    // A legacy opt-in has no alias and cannot become a 2.1 grant.
                    // Replacing a local line also needs its own confirmation.
                    schedule.disable()
                    return true
                }
                val next = if (access.permits(plan,now)) plan else LetterPlan("",0L)
                if (cold && !allowSubmission && schedule.next == plan && !next.cancelled) {
                    if (ready) LetterRun.documentReady(this)
                    return true
                }
                if (schedule.enabled && schedule.offer(next,now) && cold) LetterRun.successor(this,next)
            }
            "phoneLetterReleased" -> {
                val plan = LetterPlan.parse(args) ?: return false
                if (cold || !ready || args.length() != 3 || MessageJob.visible || !schedule.validScope() ||
                    schedule.next != plan || schedule.scope != session || !handoff.release(session,plan)) return false
                LetterRun.documentReady(this)
            }
            "phoneLetterCloseAck" -> {
                val close = schedule.closePending ?: return false
                if (args.optString("scope") != session || args.optString("scope") != close.scope ||
                    !schedule.acknowledgeClose(args)) return false
                closeSent = null
            }
            "phoneLetterResult" -> {
                val plan = LetterPlan.parse(args) ?: return false
                if (args.length() != 4 || plan.cancelled) return false
                return LetterRun.result(this, plan, args.optString("status"))
            }
            else -> return false
        }
        return true
    }

    fun begin(plan: LetterPlan, until: Long, answer: (Boolean) -> Unit) {
        // The id is a parsed lowercase UUID. No navigation or visibility
        // spoofing, no whole-page resume and no general credential bridge.
        val repair = schedule.repairOnly(plan, System.currentTimeMillis())
        allowSubmission = !repair
        val end = if (schedule.expires > 0) minOf(until, schedule.expires) else until
        view.evaluateJavascript("window.SnowPhone?.checkLetter?.('$key','${plan.id}',${plan.at},$end,$repair)") {
            answer(it == "true")
        }
    }

    fun close(plan: LetterPlan) {
        allowSubmission = false
        if (!cold) runCatching {
            view.evaluateJavascript("window.SnowPhone?.cancelLetter?.('$key','${plan.id}',${plan.at})", null)
        }
        else {
            view.stopLoading()
            view.destroy()
        }
    }

    private fun coldMessage(raw: String) {
        if (raw.length > Policy.MAX_MESSAGE || !LetterRun.uses(this) || !trusted()) return
        val call = JSONObject(raw)
        if (call.opt("v") != 1 || call.optInt("id") <= 0) return
        val args = call.optJSONObject("args") ?: return
        when (val op = call.optString("op")) {
            "phoneScope" -> {
                if (args.optString("owner") != inbox.owner || schedule.scope != InvitationClock(app).scope()) {
                    schedule.disable()
                    return
                }
                if (inbox.scope(args)) confirmScope()
            }
            "phoneReset" -> schedule.disable()
            "phoneMessage" -> {
                if (args.optString("kind") != "thread" || !acceptsMessage(args)) return
                val message = Arrival("thread", args.optString("room"), args.optString("sender"),
                    args.optString("id"), args.optLong("at"), args.optBoolean("muted"),
                    bubbles = Arrival.bubbles(args.opt("bubbles")))
                LetterRun.arrived(this, inbox.deliver(message, inbox.owner))
            }
            else -> receive(op, args) // no files, settings, links, permissions, update or general RPC
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    fun load() {
        check(cold && BuildConfig.PACK_ENTRY.isNotEmpty())
        val resident = ResidentAssets(app.assets)
        view.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            cacheMode = WebSettings.LOAD_NO_CACHE
            mediaPlaybackRequiresUserGesture = true
            javaScriptCanOpenWindowsAutomatically = false
            setSupportMultipleWindows(false)
            setGeolocationEnabled(false)
        }
        CookieManager.getInstance().setAcceptThirdPartyCookies(view, false)
        view.setDownloadListener { _, _, _, _, _ -> }
        if (WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
            WebViewCompat.addWebMessageListener(view, "SnowNative", setOf(Policy.ORIGIN)) { sender, msg, origin, main, _ ->
                if (sender === view && main && Policy.local(origin.toString())) runCatching { coldMessage(msg.data.orEmpty()) }
            }
        } else error("No scoped WebView channel")
        val fallback = if (WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) {
            WebViewCompat.addDocumentStartJavaScript(view, script, setOf(Policy.ORIGIN))
            null
        } else prelude()
        view.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest) = true
            override fun onPageFinished(view: WebView, url: String) {
                if (fallback != null && url == Policy.ORIGIN + "/" && trusted() && LetterRun.uses(this@LetterPage)) {
                    view.evaluateJavascript(script + "\nwindow.dispatchEvent(new Event('snow:phone-sync'))", null)
                }
            }
            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
                val url = request.url.toString()
                if (allows(url, request.method, request.isForMainFrame, request.isRedirect, BuildConfig.PACK_ENTRY)) {
                    // Only the guarded document and exact APIs may use the
                    // network. Missing worker scripts must not fall through
                    // to a different web deployment.
                    if (url == Policy.ORIGIN + "/public/v2/letters" && !allowSubmission)
                        return WebResourceResponse("text/plain", "UTF-8", 403, "Unavailable",
                            mapOf("Cache-Control" to "no-store"), "".byteInputStream())
                    if (request.isForMainFrame || url.startsWith(Policy.ORIGIN + "/public/")) return null
                    resident.response(request, fallback)?.let { return it }
                }
                return WebResourceResponse("text/plain", "UTF-8", 403, "Unavailable",
                    mapOf("Cache-Control" to "no-store"), "".byteInputStream())
            }
            override fun onReceivedHttpError(view: WebView, request: WebResourceRequest, response: WebResourceResponse) {
                if (request.isForMainFrame) LetterRun.unavailable(this@LetterPage)
            }
            override fun onReceivedError(view: WebView, request: WebResourceRequest, error: android.webkit.WebResourceError) {
                if (request.isForMainFrame) LetterRun.unavailable(this@LetterPage)
            }
            override fun onRenderProcessGone(view: WebView, detail: android.webkit.RenderProcessGoneDetail): Boolean {
                LetterRun.unavailable(this@LetterPage)
                return true
            }
        }
        val worker = Executors.newSingleThreadExecutor()
        Portal.beforeLoad(app, worker) { ok ->
            if (LetterRun.uses(this)) {
                if (ok && schedule.validScope()) view.loadUrl(Policy.ORIGIN + "/")
                else LetterRun.unavailable(this)
            }
        }
        worker.shutdown()
    }

    companion object {
        private var reference: WeakReference<LetterPage>? = null
        val live get() = reference?.get()
        fun attach(view: WebView) = LetterPage(view).also { reference = WeakReference(it) }
        fun detach(page: LetterPage?) {
            page?.reset()
            if (live === page) reference = null
        }

        internal fun allows(url: String, method: String, main: Boolean, redirect: Boolean, entry: String): Boolean {
            if (redirect || !Policy.local(url)) return false
            if (main) return url == Policy.ORIGIN + "/" && method == "GET"
            val path = url.removePrefix(Policy.ORIGIN)
            if (path.startsWith("/public/")) return when (path) {
                "/public/v1/config", "/public/v1/characters", "/public/v2/account",
                "/public/v2/proactive/schedule", "/public/v2/letters/hosted" -> method == "GET"
                "/public/v1/presence/resolve", "/public/v2/letters" -> method == "POST"
                else -> false
            }
            if (method != "GET") return false
            if (path.startsWith("/app.")) return entry.isNotEmpty() && path == entry
            return ResidentAssets.path(url) != null
        }
    }
}
