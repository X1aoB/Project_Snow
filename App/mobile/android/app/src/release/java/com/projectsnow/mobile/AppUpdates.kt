package com.projectsnow.mobile

import android.app.AlertDialog
import android.content.Intent
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import android.widget.Toast
import androidx.core.content.FileProvider
import androidx.core.content.edit
import androidx.core.net.toUri
import org.json.JSONObject
import java.io.File
import java.util.concurrent.Executors
import java.util.concurrent.Future

/** An upgrade is always initiated and confirmed by the phone owner. */
internal class AppUpdates(private val activity: MainActivity) {
    private val prefs = activity.getSharedPreferences("app-updates-v1", 0)
    private val worker = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())
    private val target get() = File(activity.cacheDir, "verified-updates/upgrade.apk")
    private val partial get() = File(activity.cacheDir, "incoming-upgrade.apk")
    private var task: Future<*>? = null
    private var request: PhoneRequest? = null
    private var dialog: AlertDialog? = null
    private var permission: UpdateInfo? = null
    private var next: UpdateInfo? = null
    private var ready: UpdateInfo? = null
    private var resumed = false
    private var cleared = false
    private var destroyed = false
    private val automatic = Runnable {
        val elapsed = System.currentTimeMillis() - prefs.getLong("last", 0L)
        if (resumed && !busy && elapsed !in 0 until 12 * 3600000L) checkForUpdate(false)
    }
    val busy get() = request != null || dialog?.isShowing == true || permission != null

    fun loaded() {
        // A completed upgrade should not keep a second copy of the art pack.
        if (!cleared) {
            cleared = true
            worker.execute {
                val delivered = prefs.getLong("delivered", Long.MAX_VALUE)
                val old = System.currentTimeMillis() - target.lastModified() > 86400000L
                if ((delivered <= BuildConfig.VERSION_CODE || old) && target.isFile && target.delete()) {
                    prefs.edit { remove("delivered") }
                }
                if (partial.isFile && System.currentTimeMillis() - partial.lastModified() > 86400000L)
                    partial.delete()
            }
        }
        main.removeCallbacks(automatic)
        main.postDelayed(automatic, 15000)
    }

    fun foreground() {
        resumed = true
        val allowed = permission
        permission = null
        if (allowed != null) {
            if (activity.packageManager.canRequestPackageInstalls()) install(allowed)
            else note("没有获得安装许可，未安装更新。")
        } else if (ready != null) confirm(ready!!)
        else if (next != null) offer(next!!)
    }

    fun background() { resumed = false }

    fun destroy() {
        destroyed = true
        main.removeCallbacksAndMessages(null)
        dialog?.dismiss()
        cancel()
        worker.shutdownNow()
    }

    private fun note(message: String) {
        if (!destroyed && resumed) Toast.makeText(activity, message, Toast.LENGTH_LONG).show()
    }

    private fun cancel() {
        val active = request
        request = null
        if (active != null) {
            task?.cancel(true)
            Thread { active.stop() }.start()
        }
    }

    private fun progress(title: String, size: Long = 0): (Long) -> Unit {
        val padding = (24 * activity.resources.displayMetrics.density).toInt()
        val line = TextView(activity).apply { text = if (size > 0) "准备下载…" else "请稍候…" }
        val bar = ProgressBar(activity, null, android.R.attr.progressBarStyleHorizontal).apply {
            isIndeterminate = size <= 0
            max = 100
        }
        val content = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(padding, padding, padding, 0)
            addView(line)
            addView(bar)
        }
        dialog = AlertDialog.Builder(activity).setTitle(title).setView(content)
            .setNegativeButton("取消") { _, _ -> cancel() }.setOnCancelListener { cancel() }.show()
        return { n ->
            line.text = if (size > 0 && n >= size) "正在核对安装包和签名…"
                else "已读取 " + n / 1048576 + " MB"
            if (size > 0) bar.progress = (100 * n / size).toInt()
        }
    }

    fun checkForUpdate(manual: Boolean = true) {
        if (busy || destroyed || !resumed) return
        val client = PhoneRequest(activity.applicationContext)
        request = client
        if (manual) progress("检查应用更新")
        prefs.edit { putLong("last", System.currentTimeMillis()) }
        task = worker.submit {
            val result = runCatching {
                val current = InstalledVersion.current(activity.packageManager)
                client.update { UpdateInfo.parse(JSONObject(it.reader().readText()), current) }
            }
            main.post {
                if (client !== request || destroyed) return@post
                request = null
                if (manual) dialog?.dismiss()
                val update = result.getOrNull()
                val failure = result.exceptionOrNull()
                when {
                    update != null -> offer(update)
                    !manual -> Unit
                    failure == null -> note("已经是最新的手机版本。")
                    failure is StatusFailure && failure.status == 404 -> note("官网尚未提供手机更新清单，可从文件更新。")
                    failure is StatusFailure && failure.status in setOf(401, 403, 503) -> note("更新服务暂时不可用，请稍后再试。")
                    else -> note("无法确认可用的新版本，请稍后重试。")
                }
            }
        }
    }

    private fun offer(update: UpdateInfo) {
        if (!resumed) { next = update; return }
        next = null
        dialog = AlertDialog.Builder(activity).setTitle("小吉终端有新版本")
            .setMessage(update.label + "，约 " + update.size + "。\n下载后会检查安装包和签名，由你确认安装。")
            .setPositiveButton("下载") { _, _ -> download(update, null) }
            .setNegativeButton("稍后", null).show()
    }

    fun chooseFile() {
        if (busy || destroyed) return
        activity.selectUpdate { uri ->
            if (uri != null && !destroyed) download(null, uri)
        }
    }

    private fun download(update: UpdateInfo?, uri: Uri?) {
        val client = PhoneRequest(activity.applicationContext)
        request = client
        val report = progress(if (uri == null) "下载 " + update!!.label else "检查本地安装包", update?.bytes ?: 0)
        val display: (Long) -> Unit = { n -> main.post { if (client === request && !destroyed) report(n) } }
        task = worker.submit {
            val result = runCatching {
                val file = target
                val dir = checkNotNull(file.parentFile)
                check(dir.isDirectory || dir.mkdirs())
                try {
                    val hash = if (uri != null) {
                        require(uri.scheme == "content")
                        checkNotNull(activity.contentResolver.openInputStream(uri)).use {
                            UpdateInfo.copy(it, partial, null, display)
                        }
                    } else client.apk(checkNotNull(update)) { UpdateInfo.copy(it, partial, update, display) }
                    display(partial.length())
                    val verified = UpdateInfo.inspect(activity.packageManager, partial, hash, update)
                    check(!Thread.currentThread().isInterrupted && partial.renameTo(file))
                    prefs.edit { putLong("delivered", verified.identity.code) }
                    verified
                } finally { partial.delete() }
            }
            main.post {
                if (destroyed || client !== request) return@post
                request = null
                dialog?.dismiss()
                result.onSuccess { confirm(it) }.onFailure {
                    note("无法验证此安装包。请检查网络、可用空间，或选择同一签名的更高版本。")
                }
            }
        }
    }

    private fun confirm(update: UpdateInfo) {
        if (!resumed) { ready = update; return }
        ready = null
        dialog = AlertDialog.Builder(activity).setTitle("安装更新")
            .setMessage("已验证小吉终端 " + update.label + " 的签名。\n请先保存当前进度。更新需要系统确认，应用会重新启动。")
            .setNegativeButton("稍后") { _, _ -> target.delete() }
            .setPositiveButton("继续安装") { _, _ ->
                if (activity.packageManager.canRequestPackageInstalls()) install(update)
                else {
                    permission = update
                    runCatching {
                        activity.startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                            ("package:" + activity.packageName).toUri()))
                    }.onFailure {
                        permission = null
                        note("无法打开安装许可，请使用系统文件管理器安装新版。")
                    }
                }
            }.show()
    }

    private fun install(info: UpdateInfo) {
        runCatching {
            check(target.length() == info.bytes && info.identity.code > BuildConfig.VERSION_CODE)
            val uri = FileProvider.getUriForFile(activity, activity.packageName + ".exports", target)
            activity.startActivity(Intent(Intent.ACTION_VIEW).setDataAndType(uri, "application/vnd.android.package-archive")
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION))
        }.onFailure { note("无法打开系统安装器，请使用系统文件管理器安装新版。") }
    }
}
