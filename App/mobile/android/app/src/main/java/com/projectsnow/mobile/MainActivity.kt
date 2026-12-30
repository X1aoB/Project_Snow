package com.projectsnow.mobile

import android.Manifest
import android.annotation.SuppressLint
import android.content.Intent
import android.content.res.ColorStateList
import android.content.res.Configuration
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.Outline
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.util.Base64
import android.view.Gravity
import android.view.HapticFeedbackConstants
import android.view.View
import android.view.ViewOutlineProvider
import android.view.WindowManager
import android.webkit.*
import android.widget.*
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.FileProvider
import androidx.core.content.edit
import androidx.core.net.toUri
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import org.json.JSONObject
import java.io.ByteArrayInputStream
import java.io.File
import java.util.concurrent.Executors

private typealias Answer = (Boolean) -> Unit

class MainActivity : ComponentActivity() {
    private val client: MobileDevice? by lazy { Portal.client(this) }
    private var mobileLayout = false
    private var lastInsets = ""
    private var backgrounded = false
    private var pendingBack = false
    private val homeExit = HomeExit()
    private var exitHint: Toast? = null
    private var homeVisible = false
    private var gestureVisit: Long? = null

    internal fun homeState(home: Boolean) {
        resetExit()
        homeVisible = home
    }

    internal fun isAppDocument() = ::web.isInitialized && Policy.local(web.url.orEmpty(), true) &&
        web.url?.toUri()?.encodedPath in setOf("", "/", "/index.html")

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (!hasFocus) resetExit()
    }

    internal fun resetExit() {
        homeExit.reset()
        exitHint?.cancel()
        exitHint = null
    }
    private lateinit var root: FrameLayout
    private lateinit var web: WebView
    private lateinit var cover: LinearLayout
    private lateinit var headline: TextView
    private lateinit var status: TextView
    private lateinit var retry: Button
    private lateinit var transfer: Transfer
    private val files = Executors.newSingleThreadExecutor()
    private var pendingFile: Pair<Transfer.Ready, Answer>? = null
    private var permission: Answer? = null
    private data class Selection(val callback: ValueCallback<Array<Uri>>, val kind: DocumentChoice, val page: Int)
    private var upload: Selection? = null
    private var picking = false
    private var updateFile: ((Uri?) -> Unit)? = null
    private var failed = false
    private var loaded = false
    private var waitingPage: Int? = null
    private var inbox = false
    private var noticeTicket = ""
    private var epoch = 0
    private var failureMessage: String? = null
    private var lastFeedback = 0L
    private val requestNotice = registerForActivityResult(ActivityResultContracts.RequestPermission()) {
        val answer = permission
        permission = null
        answer?.invoke(it)
    }
    internal fun askForNotifications(answer: Answer) {
        if (Build.VERSION.SDK_INT < 33 ||
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == android.content.pm.PackageManager.PERMISSION_GRANTED) {
            answer(true)
        } else if (permission != null) answer(false)
        else {
            permission = answer
            runCatching { requestNotice.launch(Manifest.permission.POST_NOTIFICATIONS) }.onFailure {
                permission = null
                answer(false)
            }
        }
    }
    private fun finishChoice(item: Selection, uri: Uri?) {
        if (upload !== item) return
        upload = null
        item.callback.onReceiveValue(uri?.takeIf {
            item.page == epoch && loaded && !failed && isAppDocument() && !isDestroyed && !isFinishing
        }?.let { arrayOf(it) })
    }
    private fun cancelChoice() { upload?.let { finishChoice(it, null) } }
    private val choose = registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        picking = false
        val item = upload ?: return@registerForActivityResult
        if (uri == null) return@registerForActivityResult finishChoice(item, null)
        files.execute {
            val accepted = runCatching { item.kind.accepts(this, uri) }.getOrDefault(false)
            runOnUiThread {
                if (upload !== item) return@runOnUiThread
                if (!accepted && item.kind == DocumentChoice.PHOTO) Toast.makeText(this,
                    "请选择一张静态 JPG、PNG 或 WebP，最大 12 MiB、长边 8192 像素、总计 2400 万像素。",
                    Toast.LENGTH_LONG).show()
                finishChoice(item, uri.takeIf { accepted })
            }
        }
    }
    private val chooseUpdate = registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        val callback = updateFile
        updateFile = null
        callback?.invoke(uri?.takeIf { it.scheme == "content" })
    }
    internal fun selectUpdate(callback: (Uri?) -> Unit) {
        if (!Policy.personal || updateFile != null) return
        updateFile = callback
        runCatching { chooseUpdate.launch(arrayOf("application/vnd.android.package-archive", "application/octet-stream")) }
            .onFailure {
                updateFile = null
                callback(null)
            }
    }
    private val save = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        val (item, answer) = pendingFile ?: return@registerForActivityResult
        pendingFile = null
        val destination = result.data?.data
        files.execute {
            val ok = runCatching {
                require(result.resultCode == RESULT_OK && destination != null && destination.scheme == "content")
                checkNotNull(contentResolver.openOutputStream(destination, "wt")).use { output ->
                    item.file.inputStream().use { input -> input.copyTo(output) }
                }
            }.isSuccess
            item.file.delete()
            runOnUiThread { answer(ok) }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        transfer = Transfer(File(cacheDir, "mobile-output"))
        for (folder in listOf("mobile-output", "mobile-cards")) {
            File(cacheDir, folder).listFiles()?.filter { it.isFile && it.lastModified() < System.currentTimeMillis() - 3600000 }
                ?.forEach { it.delete() }
        }
        WindowCompat.setDecorFitsSystemWindows(window, false)
        root = FrameLayout(this)
        setContentView(root)
        ViewCompat.setOnApplyWindowInsetsListener(root) { view, insets ->
            val safe = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
            val ime = insets.getInsets(WindowInsetsCompat.Type.ime()).bottom
            if (ime > 0 && exitHint != null) resetExit()
            if (mobileLayout && loaded) {
                // The app paints under the status/gesture bars. A landscape cutout
                // stays outside the WebView. Never resize its stage for every IME frame.
                view.setPadding(safe.left, 0, safe.right, 0)
                val occlusion = if (Build.VERSION.SDK_INT >= 30) ime else 0
                val next = "${safe.top},${safe.bottom},$occlusion"
                if (next != lastInsets) {
                    lastInsets = next
                    web.evaluateJavascript("window.SnowPhone?.insets($next)", null)
                }
            } else {
                view.setPadding(safe.left, safe.top, safe.right, maxOf(safe.bottom, ime))
            }
            WindowInsetsCompat.CONSUMED
        }
        val density = resources.displayMetrics.density
        fun dp(value: Int) = (value * density + .5f).toInt()
        cover = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setPadding(dp(28), dp(10), dp(28), dp(10))
            isClickable = true
            val size = dp(82)
            addView(ImageView(context).apply {
                setImageResource(R.drawable.xiaoji)
                importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
                outlineProvider = object : ViewOutlineProvider() {
                    override fun getOutline(view: View, outline: Outline) {
                        outline.setOval(0, 0, view.width, view.height)
                    }
                }
                clipToOutline = true
            }, size, size)
            headline = TextView(context).apply {
                textSize = 24f; text = getString(R.string.app_name); gravity = Gravity.CENTER
                setPadding(0, dp(12), 0, 0)
            }
            addView(headline)
            status = TextView(context).apply {
                textSize = 15f; gravity = Gravity.CENTER; setPadding(0, dp(10), 0, dp(19))
                maxWidth = dp(310)
                accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            }
            addView(status)
            retry = Button(context).apply {
                text = "重新连接"
                textSize = 16f
                setTextColor(Color.WHITE)
                val fill = GradientDrawable(GradientDrawable.Orientation.LEFT_RIGHT,
                    intArrayOf(Color.rgb(17, 109, 194), Color.rgb(35, 91, 174))).apply { cornerRadius = dp(26).toFloat() }
                background = RippleDrawable(ColorStateList.valueOf(0x40ffffff), fill, null)
                setOnClickListener { connect() }
            }
            addView(retry, dp(156), dp(48))
        }
        root.addView(cover)
        inbox = intent.action == "com.projectsnow.mobile.INBOX"
        noticeTicket = Policy.ticket(intent.getStringExtra("ticket"))
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackStarted(backEvent: androidx.activity.BackEventCompat) {
                gestureVisit = homeExit.visit
            }
            override fun handleOnBackCancelled() { gestureVisit = null }
            override fun handleOnBackPressed() {
                val visit = gestureVisit ?: homeExit.visit
                gestureVisit = null
                if (!loaded || failed) { moveTaskToBack(true); return }
                if (pendingBack || visit != homeExit.visit) return
                pendingBack = true
                val initial = web
                val page = epoch
                val fromHome = homeVisible
                web.evaluateJavascript("window.SnowPhone?.back?.() ?? window.SnowMobileBridge?.back?.() ?? window.SnowSiteFiles?.back?.() ?? null") { handled ->
                    if (initial !== web || page != epoch) return@evaluateJavascript
                    pendingBack = false
                    if (isFinishing || isDestroyed || visit != homeExit.visit) return@evaluateJavascript
                    if (handled == "true") {
                        resetExit()
                        return@evaluateJavascript
                    }
                    val privacy = web.url?.toUri()?.path?.startsWith("/privacy") == true
                    if (Policy.personal && !privacy) {
                        if (!fromHome || handled != "false" || !web.hasWindowFocus()) return@evaluateJavascript
                        if (!homeExit.unhandled(android.os.SystemClock.elapsedRealtime())) {
                            exitHint?.cancel()
                            exitHint = Toast.makeText(this@MainActivity, "再划一次退出", Toast.LENGTH_SHORT).also { it.show() }
                            return@evaluateJavascript
                        }
                        resetExit()
                        moveTaskToBack(true)
                        return@evaluateJavascript
                    }
                    if (web.canGoBack() && (privacy || (Policy.online && !Policy.personal && handled == "null"))) web.goBack()
                    else moveTaskToBack(true)
                }
            }
        })
        themeBars()
        connect()
    }

    private var appDark: Boolean? = null
    private fun themeBars() {
        val dark = appDark ?: ((resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES)
        WindowCompat.getInsetsController(window, root).apply {
            isAppearanceLightStatusBars = !dark
            isAppearanceLightNavigationBars = !dark
        }
        val sky = if (dark) Color.rgb(13, 21, 32) else Color.rgb(234, 243, 251)
        root.setBackgroundColor(sky)
        cover.background = GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM,
            intArrayOf(sky, if (dark) Color.rgb(19, 39, 62) else Color.WHITE))
        headline.setTextColor(if (dark) Color.rgb(156, 207, 251) else Color.rgb(21, 102, 179))
        status.setTextColor(if (dark) Color.rgb(201, 219, 239) else Color.rgb(50, 74, 98))
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        themeBars()
    }

    private fun cover(message: String, error: Boolean) {
        setMobileLayout(false)
        waitingPage = null
        failed = error
        loaded = false
        if (::web.isInitialized && web.parent === root) web.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS
        status.text = message
        retry.visibility = if (error) View.VISIBLE else View.GONE
        cover.visibility = View.VISIBLE
        cover.bringToFront()
    }

    private fun ready() {
        if (failed || isDestroyed || isFinishing || web.parent !== root) return
        if (waitingPage != null && (waitingPage != epoch || !Policy.personal || !isAppDocument())) return
        waitingPage = null
        web.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_AUTO
        loaded = true
        cover.visibility = View.GONE
        client?.loaded(web)
        openInbox()
    }

    private fun setMobileLayout(enabled: Boolean) {
        if (mobileLayout == enabled) return
        mobileLayout = enabled
        lastInsets = ""
        @Suppress("DEPRECATION")
        window.setSoftInputMode(if (enabled && Build.VERSION.SDK_INT >= 30)
            WindowManager.LayoutParams.SOFT_INPUT_ADJUST_NOTHING else WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
        ViewCompat.requestApplyInsets(root)
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun connect() {
        cancelChoice()
        epoch++
        transfer.abort()
        if (::web.isInitialized && web.parent === root) {
            root.removeView(web)
            web.destroy()
        }
        failureMessage = null
        cover(getString(R.string.connecting), false)
        WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG)
        web = WebView(this)
        web.isForceDarkAllowed = false
        // AndroidX handles the release event. Record only the initial key-down
        // visit and swallow auto-repeat from a held physical back key.
        web.setOnKeyListener { _, key, event ->
            if (key != android.view.KeyEvent.KEYCODE_BACK || event.action != android.view.KeyEvent.ACTION_DOWN)
                false
            else if (event.repeatCount > 0) true
            else { gestureVisit = homeExit.visit; false }
        }
        // Old previews served unversioned imports with heuristic HTTP caching.
        // Only discard HTTP resources on upgrade, never the cookies, drafts or IndexedDB.
        val preferences = getPreferences(MODE_PRIVATE)
        if (preferences.getInt("webCacheBuild", 0) != BuildConfig.VERSION_CODE) {
            web.clearCache(true)
            web.settings.cacheMode = WebSettings.LOAD_NO_CACHE
            preferences.edit { putInt("webCacheBuild", BuildConfig.VERSION_CODE) }
        }
        root.addView(web, 0)
        web.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS
        web.setBackgroundColor(Color.TRANSPARENT)
        web.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            setSupportMultipleWindows(false)
            javaScriptCanOpenWindowsAutomatically = false
            mediaPlaybackRequiresUserGesture = true
            setGeolocationEnabled(false)
        }
        CookieManager.getInstance().apply {
            setAcceptCookie(true)
            setAcceptThirdPartyCookies(web, false)
        }
        if (WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
            WebViewCompat.addWebMessageListener(web, "SnowNative", setOf(Policy.ORIGIN)) { view, message, origin, main, reply ->
                if (main && view === web && Policy.local(origin.toString()) && Policy.local(view.url.orEmpty(), true)) {
                    val page = epoch
                    runCatching { receive(message.data.orEmpty()) { text ->
                        if (page == epoch && !isDestroyed && WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
                            runCatching { reply.postMessage(text) }
                        }
                    } }
                }
            }
        } else {
            cover("当前系统浏览器不支持安全通信。可在浏览器中访问 snow.xiaob.dev 使用网页版。", true)
            return
        }
        client?.prepare(web)
        web.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                val url = request.url.toString()
                if (view === web && client?.official(request) == true) return true
                if (request.isForMainFrame && Policy.local(url, true)) return false
                if (Policy.personal && Policy.local(url)) return true
                if (!request.isForMainFrame && Policy.challenge(url)) return false
                if (request.isForMainFrame && request.hasGesture() && Policy.external(url)) {
                    runCatching { startActivity(Intent(Intent.ACTION_VIEW, request.url)) }
                }
                return true
            }
            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
                if (Policy.local(request.url.toString(), request.isForMainFrame)) return client?.intercept(request)
                if (!request.isForMainFrame && Policy.challenge(request.url.toString())) return null
                return WebResourceResponse("text/plain", "UTF-8", 403, "Outside application", emptyMap(), ByteArrayInputStream(byteArrayOf()))
            }
            override fun onPageStarted(view: WebView, url: String, favicon: Bitmap?) {
                if (view !== web) return
                cancelChoice()
                client?.documentChanged()
                epoch++
                if (waitingPage != null) cover(getString(R.string.connecting), false)
                homeState(false)
                pendingBack = false
                setMobileLayout(false)
                transfer.abort()
                loaded = false
                if (!Policy.local(url, true)) { view.stopLoading(); cover("无法打开这个地址。", true) }
            }
            override fun onPageFinished(view: WebView, url: String) {
                if (view !== web || failed || !Policy.local(url, true)) return
                if (url.toUri().path?.startsWith("/privacy") == true) { ready(); return }
                val page = epoch
                fun current() = !isDestroyed && !isFinishing && view === web && epoch == page && !failed &&
                    (!Policy.personal || (isAppDocument() &&
                        url.substringBefore('#') == view.url?.substringBefore('#')))
                // The public site can roll out independently of this Android
                // build. A normal web-only release does not send native ready.
                if (Policy.online) {
                    view.evaluateJavascript("!!document.getElementById('chat-app')") { site ->
                        if (!current()) return@evaluateJavascript
                        if (site == "true") {
                            if (!loaded) ready()
                        } else if (site == "false") {
                            client?.accessRejected()
                            if (Policy.personal && !loaded) disconnected()
                        }
                    }
                }
                // A busy renderer can delay both the DOM check and the
                // site's ready event. A timeout alone is not a rejection.
                // Keep the same document and its unsaved work behind the
                // cover. Only the user can start a replacement navigation.
                if (!loaded) view.postDelayed({
                    if (!current() || loaded) return@postDelayed
                    if (Policy.personal) {
                        cover("页面还在启动，可以继续等待。重新连接会重新加载页面。", false)
                        waitingPage = page
                        retry.visibility = View.VISIBLE
                    } else disconnected()
                }, 30000)
            }
            override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
                if (view === web && request.isForMainFrame) disconnected()
            }
            override fun onReceivedHttpError(view: WebView, request: WebResourceRequest, response: WebResourceResponse) {
                if (view === web && request.isForMainFrame && response.statusCode >= 400) {
                    if (response.statusCode in setOf(401,403,503)) client?.accessRejected()
                    if ((Policy.personal || Policy.online) && response.statusCode == 503) {
                        failureMessage = "服务暂时不可用，请稍后重新连接。"
                    }
                    disconnected()
                }
            }
            override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
                if (view === web) {
                    cancelChoice()
                    client?.documentChanged()
                    epoch++
                    transfer.abort()
                    root.removeView(view)
                    view.destroy()
                    cover("页面已暂停。重新连接会恢复已保存的记录。", true)
                }
                return true
            }
        }
        web.webChromeClient = object : WebChromeClient() {
            override fun onShowFileChooser(view: WebView, callback: ValueCallback<Array<Uri>>, params: FileChooserParams): Boolean {
                if (view !== web || !loaded || failed || !isAppDocument() || upload != null || picking ||
                    !view.hasWindowFocus() || updateFile != null || client?.viewingOfficial == true) return false
                val kind = DocumentChoice.select(params.acceptTypes, params.mode, params.isCaptureEnabled) ?: return false
                val item = Selection(callback, kind, epoch)
                upload = item
                fun open(allowed: Boolean) {
                    if (upload !== item) return
                    if (!allowed || view !== web || epoch != item.page || !view.hasWindowFocus() ||
                        !isAppDocument() || failed || isFinishing || isDestroyed) return finishChoice(item, null)
                    picking = true
                    runCatching { choose.launch(kind.types.toTypedArray()) }.onFailure {
                        picking = false
                        finishChoice(item, null)
                    }
                }
                if (kind == DocumentChoice.PHOTO) {
                    // WebChromeClient supplies the top URL even for an iframe.
                    // Require the top document's own recent input activation.
                    view.evaluateJavascript("window.SnowPhone?.consumePhoto?.() === true") { open(it == "true") }
                } else open(true)
                return true
            }
        }
        val initial = web
        val started = epoch
        Portal.beforeLoad(this, files) { ok ->
            if (isDestroyed || isFinishing || initial !== web || started != epoch) return@beforeLoad
            if (ok) initial.loadUrl(Policy.ORIGIN + if (inbox) "/#list" else "/")
            else cover("无法初始化浏览器，请检查系统 WebView 后重新连接。", true)
        }
    }

    private fun disconnected() = cover(failureMessage ?: getString(R.string.disconnected), true)

    private fun receive(raw: String, reply: (String) -> Unit) {
        if (raw.length > Policy.MAX_MESSAGE) return
        val call = JSONObject(raw)
        val id = call.getInt("id")
        if (id < 1 || call.optInt("v") != 1) return
        val answer: Answer = { value -> reply(JSONObject().put("id", id).put("ok", value).toString()) }
        val args = call.optJSONObject("args") ?: JSONObject()
        try {
            val op = call.getString("op")
            if (client?.receive(op, args, answer) == true) return
            when (op) {
                "phoneLayout" -> { setMobileLayout(Policy.personal && loaded); answer(mobileLayout) }
                "ready" -> { if (!loaded) ready(); answer(loaded) }
                "unavailable" -> { disconnected(); answer(true) }
                "theme" -> { appDark = args.getBoolean("dark"); themeBars(); answer(true) }
                "haptic" -> {
                    val now = android.os.SystemClock.elapsedRealtime()
                    if (now - lastFeedback >= 60 && web.hasWindowFocus()) {
                        web.performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK)
                        lastFeedback = now
                    }
                    answer(true)
                }
                "noticeState" -> answer(noticesAllowed())
                "noticeRequest" -> {
                    askForNotifications { answer(it && noticesAllowed()) }
                }
                "notice" -> {
                    val ticket = Policy.ticket(args.optString("ticket"))
                    val post = ticket.isNotEmpty() && !web.hasWindowFocus() && noticesAllowed()
                    if (post) showNotice(false, ticket = ticket, sender = args.optString("name"))
                    answer(post)
                }
                "clearNotices" -> { clearNotices(); answer(true) }
                "alarms" -> {
                    val times = args.getJSONArray("times")
                    require(times.length() <= Policy.MAX_ALARMS)
                    replaceReminders(List(times.length()) { times.getLong(it) })
                    answer(true)
                }
                "begin" -> {
                    check(pendingFile == null)
                    transfer.begin(args.getString("name"), args.getString("mime"), args.getInt("size"))
                    answer(true)
                }
                "chunk" -> {
                    transfer.write(Base64.decode(args.getString("data"), Base64.NO_WRAP))
                    answer(true)
                }
                "abort" -> { transfer.abort(); answer(true) }
                "fileNotSaved" -> {
                    if (Policy.personal) Toast.makeText(this, "文件未保存，请检查目标文件夹或重试。", Toast.LENGTH_SHORT).show()
                    answer(true)
                }
                "finish" -> send(transfer.finish(), answer)
                else -> answer(false)
            }
        } catch (_: Exception) {
            transfer.abort()
            answer(false)
        }
    }

    private fun send(item: Transfer.Ready, answer: Answer) {
        if (item.type == "image/png") {
            val dir = File(cacheDir, "mobile-cards").apply { mkdirs() }
            val card = File(dir, System.nanoTime().toString() + ".png")
            check(item.file.renameTo(card))
            val uri = FileProvider.getUriForFile(this, "$packageName.exports", card)
            val intent = Intent(Intent.ACTION_SEND).setType(item.type)
                .putExtra(Intent.EXTRA_STREAM, uri).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            startActivity(Intent.createChooser(intent, "分享图片"))
            answer(true)
        } else {
            pendingFile = item to answer
            try {
                save.launch(Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                    .setType(item.type).putExtra(Intent.EXTRA_TITLE, item.name))
            } catch (failure: Exception) {
                pendingFile = null
                item.file.delete()
                throw failure
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        inbox = intent.action == "com.projectsnow.mobile.INBOX"
        noticeTicket = Policy.ticket(intent.getStringExtra("ticket"))
        openInbox()
    }

    private fun openInbox() {
        if (inbox && loaded) {
            if (Policy.personal && web.url?.toUri()?.path?.startsWith("/privacy") == true) {
                connect()
                return
            }
            inbox = false
            val ticket = noticeTicket
            noticeTicket = ""
            if (Policy.personal) client?.open(ticket, web)
            else web.evaluateJavascript("window.SnowMobileBridge?.inbox?.(${JSONObject.quote(ticket)})", null)
        }
    }

    override fun onPause() {
        resetExit()
        if (loaded) {
            web.evaluateJavascript("(window.SnowPhone || window.SnowMobileBridge)?.pause?.()", null)
            CookieManager.getInstance().flush()
        }
        super.onPause()
    }

    override fun onStop() {
        // Give the document its visibilitychange event before throttling Web Audio.
        client?.background()
        if (loaded && web.parent === root) {
            backgrounded = true
            web.onPause()
        }
        super.onStop()
    }

    override fun onResume() {
        super.onResume()
        client?.foreground()
        if (loaded && client?.viewingOfficial != true) {
            if (backgrounded) web.onResume()
            web.evaluateJavascript("(window.SnowPhone || window.SnowMobileBridge)?.resume?.()", null)
            lastInsets = ""
            ViewCompat.requestApplyInsets(root)
        }
        backgrounded = false
    }

    override fun onDestroy() {
        epoch++
        client?.destroy()
        updateFile = null
        cancelChoice()
        pendingFile?.first?.file?.delete()
        transfer.abort()
        files.shutdown()
        if (::web.isInitialized && web.parent === root) { root.removeView(web); web.destroy() }
        super.onDestroy()
    }
}
