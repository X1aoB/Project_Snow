package com.projectsnow.mobile

import android.app.AlertDialog
import android.content.Intent
import android.provider.Settings
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.widget.Toast
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import java.util.UUID
import org.json.JSONObject

internal class InstalledApp(private val activity: MainActivity) : MobileDevice {
    private val resident = ResidentAssets(activity.assets)
    private val updates = AppUpdates(activity)
    private val officialPage = OfficialPage(activity)
    override val viewingOfficial get() = officialPage.showing
    private val inbox = PhoneInbox(activity)
    private val reminder = InvitationClock(activity)
    private val standby = BackgroundStatus(activity)
    private val letters = LetterSchedule(activity)
    private val accountMail = AccountLetterSchedule(activity)
    private var document: LetterPage? = null
    private var currentPlan = 0L
    private var planScope: String? = null
    private val tapKey = UUID.randomUUID().toString()
    private val script by lazy {
        activity.assets.open("phone.js").bufferedReader().use { it.readText() }
            .replace("__ACCOUNT_TAP__", tapKey)
    }
    @Volatile private var entryPrelude: ByteArray? = null
    private val exports by lazy { activity.assets.open("web-files.js").bufferedReader().use { it.readText() } }
    private var page: WebView? = null
    private var active = false
    private var acknowledged = false
    private var dialog: AlertDialog? = null

    override fun prepare(web: WebView) {
        LetterPage.detach(document)
        document = LetterPage.attach(web)
        page = null
        currentPlan = 0
        planScope = null
        acknowledged = false
        val bootstrap = document!!.script + "\n" + script + "\n"
        val installed = WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT) &&
            runCatching { WebViewCompat.addDocumentStartJavaScript(web, bootstrap, setOf(Policy.ORIGIN)) }.isSuccess
        // WebView 91 has origin-scoped messages but no document-start API.
        // The pinned app module must see the phone API before constructing
        // its host object. Keep loaded() for future, network-only revisions.
        entryPrelude = if (installed) null else document!!.prelude()
    }

    override fun intercept(request: WebResourceRequest) = resident.response(request, entryPrelude)

    override fun documentChanged() {
        document?.reset()
        currentPlan = 0
        planScope = null
        acknowledged = false
    }

    override fun accessRejected() {
        accountMail.clear()
        documentChanged()
        letters.disable()
        currentPlan = 0
        planScope = null
        reminder.withdraw()
        inbox.checkpoint()?.let { inbox.finish(it, ReadBatch("", reset = true)) }
    }

    override fun official(request: WebResourceRequest): Boolean {
        if (!OfficialPage.intentional(request.url.toString(), request.method, request.isForMainFrame,
                request.hasGesture(), request.isRedirect)) return false
        val original = page ?: return true
        if (!active || !activity.isAppDocument() || !original.hasWindowFocus() || viewingOfficial || updates.busy) return true
        val focused = original.hasFocus()
        original.evaluateJavascript("window.SnowPhone?.pause?.(); window.projectSnowVoice?.leave?.()", null)
        original.visibility = android.view.View.INVISIBLE
        original.onPause()
        updates.background()
        officialPage.show(returned = {
            if (page === original && !activity.isFinishing && !activity.isDestroyed) {
                original.visibility = android.view.View.VISIBLE
                if (active) {
                    original.onResume()
                    original.evaluateJavascript("window.SnowPhone?.resume?.()", null)
                    if (focused) original.requestFocus()
                    updates.foreground()
                }
            }
        }, update = { if (active && !updates.busy) updates.checkForUpdate() })
        return true
    }

    override fun loaded(web: WebView) {
        if (!HomePage.accepts(web.url.orEmpty())) return
        page = web
        acknowledged = false
        // Idempotent fallback for Android WebViews with no document-start support.
        web.evaluateJavascript(exports, null)
        web.evaluateJavascript(document!!.script + "\n" + script + if (active) "\nwindow.SnowPhone?.resume?.();" else "\nwindow.SnowPhone?.pause?.();", null)
        sync(permission = inbox.waitingForCursor)
        updates.loaded()
    }

    private fun sync(permission: Boolean = false) {
        page?.evaluateJavascript("window.SnowPhone?.sync?.(" + inbox.synced + ")", null)
        if (permission && inbox.synced)
            page?.evaluateJavascript("window.SnowPhone?.requestSync?.('permission')", null)
        status()
    }

    private fun status() {
        page?.evaluateJavascript("window.SnowPhone?.status?.(" + inbox.enabled + "," + inbox.allowed() + "," +
            (standby.enabled && standby.allowed) + ")", null)
    }

    private fun note(message: String) {
        if (!activity.isDestroyed && !activity.isFinishing)
            Toast.makeText(activity, message, Toast.LENGTH_SHORT).show()
    }

    private fun checkState(): String {
        if (!inbox.cloud) return "云记录未开启或本机已暂停"
        if (!inbox.allowed()) return "系统已拦截通知"
        if (inbox.waitingForCursor) return "等待本机同步，请在账号页确认"
        if (!inbox.scheduled) return "系统暂未安排，请稍后回来重试"
        val format = android.text.format.DateFormat.getTimeFormat(activity)
        val latest = if (inbox.checkedAt > 0) "上次检查 " + format.format(java.util.Date(inbox.checkedAt)) + " · " else ""
        return latest + if (inbox.due <= System.currentTimeMillis()) "已到期，等待系统联网调度"
            else "预计 " + format.format(java.util.Date(inbox.due)) + " 后检查"
    }

    internal fun options() {
        if (!active || dialog?.isShowing == true || updates.busy || activity.isFinishing || activity.isDestroyed) return
        val blocked = inbox.enabled && !inbox.allowed()
        val choices = mutableListOf<Pair<String, () -> Unit>>()
        if (blocked || standby.enabled && !standby.allowed) choices += "系统或通知通道已拦截，前往设置" to { notificationSettings() }
        if (inbox.owner.isNotEmpty()) {
            if (!standby.enabled) {
                val reason = standby.pausedReason?.let { " · $it" }.orEmpty()
                choices += "开启常驻后台提醒$reason" to { standbyDialog() }
            }
            else {
                if (inbox.synced || letters.enabled || accountMail.checkpoint() != null)
                    choices += "临时加快收件 · " + InboxSession.state(activity) to { startSession() }
                choices += "停止后台提醒 · " + standby.description() to {
                    standby.stop()
                    sync()
                    note(if (accountMail.enabled) "已停止手机检查。账号来信仍开启，请到「通讯线路」管理费用许可。"
                        else if (letters.independent) "已停止提醒。本机后台来信仍开启，可能产生费用。"
                        else "已停止手机后台任务，仍可在应用运行时接收通知")
                }
            }
            if (!accountMail.enabled && letters.enabled) {
                val label = if (letters.independent) "本机后台来信" else "旧版后台来信"
                choices += "关闭$label" to {
                    val close = letters.requestClose()
                    if (close != null) document?.forgetLocal(close) else document?.forgetLocal()
                    note("已关闭$label，已发出的请求仍可能产生费用")
                }
            } else if (!accountMail.enabled) choices += "开启本机后台来信" to {
                val current = document
                if (current == null) explainLocal()
                else current.askLocal { if (current === document) explainLocal() }
            }
            if (accountMail.enabled) {
                choices += accountMail.description() to {
                    dialog = AlertDialog.Builder(activity).setTitle("账号来信")
                        .setMessage(accountMail.description() + "\n\n手机仅检查账号中已送达的来信。停止手机提醒不会关闭账号的费用许可，请到「通讯线路」关闭账号后台来信。")
                        .setPositiveButton("知道了", null).show()
                }
            }
        } else choices += "后台提醒 · 需要先登录" to {
            note("请先在「我的 → 账号与记录」登录，再选择主动来信或云记录")
        }
        if (inbox.enabled) {
            choices += "关闭角色消息通知" to {
                inbox.enable(false)
                sync()
                note(if (letters.independent) "已关闭通知。本机后台来信仍开启，可能产生费用。" else "已关闭角色消息通知")
            }
            if (inbox.synced) {
                choices += "关闭云消息后台检查" to {
                    // Withdrawal must work even when system permission is
                    // denied. Re-enabling the runtime channel can fail here.
                    inbox.stopChecks()
                    sync()
                    note("已关闭云消息后台检查")
                }
            } else if (inbox.cloud && !blocked) choices += "开启云消息后台检查" to { explain(true) }
        } else choices += "开启角色消息通知" to { explain(false) }
        if (inbox.synced) choices += "后台检查 · " + checkState() to {
            inbox.refresh()
            if (inbox.waitingForCursor) sync(permission = true)
            note(checkState())
        }
        if (reminder.current()) {
            val state = if (reminder.pending) "已安排" else "等待有效计划"
            choices += "关闭来信到时提醒 · $state" to {
                reminder.clear()
                note("已关闭来信到时提醒")
            }
        } else if (!accountMail.enabled && !letters.enabled && planScope != null && planScope == reminder.scope() &&
            InvitationClock.future(currentPlan, System.currentTimeMillis())) {
            choices += "开启来信到时提醒" to { explainReminder() }
        }
        choices += "检查应用更新" to { updates.checkForUpdate() }
        choices += "从手机文件更新" to { updates.chooseFile() }
        val title = "小吉终端 " + BuildConfig.VERSION_NAME
        dialog = AlertDialog.Builder(activity).setTitle(title)
            .setItems(choices.map { it.first }.toTypedArray()) { _, which -> choices[which].second() }
            .setNegativeButton("完成", null).show()
    }

    private fun notificationSettings() {
        runCatching {
            activity.startActivity(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                .putExtra(Settings.EXTRA_APP_PACKAGE, activity.packageName))
        }.onFailure { note("请到系统设置中允许小吉终端通知") }
    }

    private fun standbyDialog() {
        val owner = inbox.owner
        val cloud = inbox.cloud
        val text = "允许系统持续安排收件，通知不含正文，可在通知栏停止。省电和网络限制可能延迟通知。强行停止后不会继续。" +
            (if (cloud) "\n\n同时检查已有云消息。" else "") +
            "\n\n如已在「通讯线路」授权账号后台来信，手机只检查已送达的信件，无需云记录。停止手机检查不会撤销账号授权。" +
            "\n\n本机线路需单独确认费用。允许通知不会调用模型。"
        dialog = AlertDialog.Builder(activity).setTitle("常驻后台提醒").setMessage(text)
            .setNegativeButton("取消", null).setPositiveButton("开启常驻") { _, _ ->
                activity.askForNotifications { granted ->
                    if (activity.isDestroyed || inbox.owner != owner) return@askForNotifications
                    if (granted && inbox.enable(true, cloud && inbox.cloud) && standby.enable()) {
                        sync(permission = inbox.synced)
                        if (inbox.synced && !InboxSession.start(activity, includeAccount = false)) note("系统限制前台服务，改用系统调度")
                    } else {
                        if (!standby.enabled) inbox.stopChecks()
                        blockedDialog()
                    }
                }
            }.show()
    }

    private fun startSession() {
        val mail = accountMail.checkpoint()?.generation
        val text = if (mail != null)
            "手机在后台约每 5 分钟检查账号中已送达的来信，无需开启云记录，不会发起对话。"
        else "仅使用已开启的云消息检查或主动来信计划。"
        dialog = AlertDialog.Builder(activity).setTitle("限时收件")
            .setMessage(text + "前台服务最长 150 分钟，结束后使用系统调度。省电、免打扰或网络限制可能延迟提醒。")
            .setPositiveButton("开始") { _, _ ->
                if (mail != accountMail.checkpoint()?.generation || !InboxSession.start(activity, includeAccount = mail != null))
                    note("请确认系统权限和当前收件设置后重试")
            }.setNegativeButton("取消", null).show()
    }

    private fun explainLocal() {
        if (!active || activity.isFinishing || activity.isDestroyed) return
        dialog = AlertDialog.Builder(activity).setTitle("本机后台来信尚未开启")
            .setMessage("请登录，在「通讯线路」保存本机线路并选择型号，到「我的 → 聊天」开启「她们主动发消息」。仅本次使用的线路和配对订阅无法在后台独立写信。账号托管线路请在「通讯线路」管理。\n\n请联网并等待有效计划，再回来确认费用。授权与系统通知分开，省电或系统后台限制可能让来信延迟。")
            .setPositiveButton("知道了", null).show()
    }

    private fun blockedDialog() {
        dialog = AlertDialog.Builder(activity).setTitle("通知尚未开启")
            .setMessage("请在系统设置中允许「小吉终端」「角色消息」和「后台运行状态」通知，再回来开启。")
            .setPositiveButton("前往设置") { _, _ -> notificationSettings() }
            .setNegativeButton("取消", null).show()
    }

    private fun explainReminder() {
        val scope = planScope ?: return
        val at = currentPlan
        dialog = AlertDialog.Builder(activity).setTitle("来信到时提醒")
            .setMessage("仅按个人主动来信计划，在离开终端后提醒你回来看看。到时不代表已有新消息，不会在后台生成回复或扣费。系统省电可能使提醒延迟，免打扰时不提醒。")
            .setNegativeButton("取消", null)
            .setPositiveButton("同意并开启") { _, _ ->
                activity.askForNotifications { granted ->
                    if (activity.isDestroyed || scope != planScope || at != currentPlan) return@askForNotifications
                    if (granted && reminder.enable(scope, at)) {
                        sync() // request the current plan again, preserving the cloud tracking flag
                        note("已开启来信到时提醒")
                    }
                    else note("尚未安排提醒，请确认通知权限和当前计划")
                }
            }.show()
    }

    private fun explain(backgroundOnly: Boolean) {
        val cloud = inbox.cloud
        val owner = inbox.owner
        val content = "收到新消息时显示「角色名发来一条消息」，点击可打开对应对话。通知不含正文，遵守免打扰和群静音。" +
            if (cloud) "\n\n后台检查显示常驻状态，约每 15 分钟查看一次已有云消息，不发起对话。前台收件服务最长 150 分钟，之后改用系统调度。省电或网络可能延迟提醒。主动来信需单独确认。"
            else "\n\n当前只提醒应用运行时收到的消息。到「我的 → 账号与记录」登录并开启云记录后，可启用云消息后台检查。"
        fun optIn(background: Boolean) {
            activity.askForNotifications { allowed ->
                if (activity.isDestroyed || owner != inbox.owner) return@askForNotifications
                if (allowed && inbox.enable(true, background) && (!background || standby.enable())) {
                    sync(permission = background)
                    if (background) InboxSession.start(activity, includeAccount = false)
                    note(if (background) "角色通知和云消息后台检查已开启" else "已开启角色消息通知")
                } else {
                    if (background && !standby.enabled) inbox.stopChecks()
                    blockedDialog()
                }
            }
        }
        dialog = AlertDialog.Builder(activity).setTitle("角色消息通知").setMessage(content)
            .setNegativeButton("取消", null)
            .setPositiveButton(if (cloud) "开启后台检查" else "开启通知") { _, _ -> optIn(cloud) }
            .apply { if (cloud && !backgroundOnly) setNeutralButton("仅运行时") { _, _ -> optIn(false) } }
            .show()
    }

    override fun receive(op: String, args: JSONObject, reply: (Boolean) -> Unit): Boolean {
        val ok = when (op) {
            "homeState" -> { activity.homeState(args.optBoolean("home")); true }
            "phoneOptions" -> {
                if (active && page?.hasWindowFocus() == true) { options(); true } else false
            }
            "phoneScope" -> {
                val wasEnabled = inbox.enabled
                val accepted = inbox.scope(args)
                if (accepted) document?.confirmScope()
                if (accepted && planScope != reminder.scope()) {
                    planScope = null
                    currentPlan = 0
                    reminder.current()
                }
                if (accepted && !acknowledged && page != null) {
                    acknowledged = true
                    page?.evaluateJavascript("window.SnowPhone?.scopeReady?.()", null)
                }
                if (wasEnabled && !inbox.enabled) status()
                accepted
            }
            "phoneReset" -> { documentChanged(); inbox.clear(); sync(); true }
            "phoneAccountLetters" -> {
                if (document?.trusted() != true || document?.session != reminder.scope()) return false
                val accepted = accountMail.confirm(args)
                if (accepted && accountMail.enabled) {
                    currentPlan = 0
                    planScope = null
                }
                if (accepted) standby.refresh()
                accepted
            }
            "phoneLetterPlan", "phoneLetterReady", "phoneLetterResult", "phoneLetterReleased", "phoneLetterCloseAck" ->
                document?.receive(op, args) == true
            "phoneLetterConsent" -> {
                val current = document ?: return false
                if (!active || !activity.isAppDocument() || !current.view.hasWindowFocus()) return false
                when (current.acceptLocal(args)) {
                    "approved" -> note("已开启本机后台来信，系统通知可另设")
                    "cancelled" -> Unit
                    "unavailable" -> { current.forgetLocal(); explainLocal() }
                    else -> return false
                }
                true
            }
            "phoneInvitation" -> {
                if (accountMail.enabled) return false
                if (args.length() != 1 || args.opt("at") !is Number || !activity.isAppDocument()) return false
                val at = args.optLong("at", -1)
                val now = System.currentTimeMillis()
                val scope = reminder.scope()
                if (at == 0L && args.optDouble("at") == 0.0) {
                    currentPlan = 0
                    reminder.withdraw()
                    reply(true)
                    return true
                }
                if (scope == null) {
                    planScope = null
                    currentPlan = 0
                    reminder.clear()
                    return false
                }
                if (at < 0 || at.toDouble() != args.optDouble("at") ||
                    at != 0L && !InvitationClock.future(at,now)) {
                    currentPlan = 0
                    if (reminder.current()) reminder.plan(0)
                    return false
                }
                planScope = scope
                currentPlan = at
                if (reminder.current()) reminder.plan(at, now)
                true
            }
            "phoneCursor" -> inbox.acceptCursor(args.optString("owner"), args.optString("cursor"))
            "phoneRead" -> active && acknowledged && activity.isAppDocument() &&
                inbox.read(args.optString("kind"), args.optString("room"))
            "phoneLetterRead" -> active && acknowledged && activity.isAppDocument() &&
                document?.trusted() == true && inbox.acknowledgeLetter(args, document?.session)
            "phoneMessage" -> {
                if (document?.acceptsMessage(args) != true) return false
                val message = Arrival(args.optString("kind"), args.optString("room"), args.optString("sender"),
                    args.optString("id"), args.optLong("at"), args.optBoolean("muted"),
                    bubbles = Arrival.bubbles(args.opt("bubbles")))
                val reading = active && page?.hasWindowFocus() == true && args.optBoolean("reading")
                val posted = inbox.deliver(message, args.optString("owner", inbox.owner), reading)
                if (message.kind == "thread") document?.let { LetterRun.arrived(it, posted) }
                posted
            }
            else -> return false
        }
        reply(ok)
        return true
    }

    override fun open(ticket: String, web: WebView) {
        val route = inbox.take(ticket) ?: Room("list", "", inbox.owner, false)
        if (route.eventId != null) {
            if (page !== web || !HomePage.accepts(web.url.orEmpty())) return
            val args = listOf(tapKey, route.room, route.owner, route.eventId).joinToString(",") { JSONObject.quote(it) }
            web.evaluateJavascript("window.SnowPhone?.openAccount?.(" + args + ")", null)
            return
        }
        val args = listOf(route.kind, route.room, route.owner).joinToString(",") { JSONObject.quote(it) }
        web.evaluateJavascript("window.SnowPhone?.open?.(" + args + "," + route.remote + ")", null)
    }

    override fun foreground() {
        active = true
        MessageJob.visible = true
        standby.honorUserStop()
        LetterRun.cancel()
        document?.returned()
        letters.restore()
        reminder.foreground()
        inbox.refresh()
        if (inbox.waitingForCursor) sync(permission = true)
        status()
        if (!viewingOfficial) updates.foreground()
    }

    override fun background() {
        active = false
        MessageJob.visible = false
        document?.leave()
        letters.restore(force = letters.next?.at?.let { it <= System.currentTimeMillis() } == true)
        inbox.refresh()
        updates.background()
    }

    override fun destroy() {
        LetterPage.detach(document)
        document = null
        if (active) background()
        officialPage.dismiss()
        dialog?.dismiss()
        updates.destroy()
        page = null
    }
}

internal object HomePage {
    fun accepts(url: String): Boolean = Policy.local(url, true) &&
        java.net.URI(url).rawPath in setOf("", "/", "/index.html")
}
