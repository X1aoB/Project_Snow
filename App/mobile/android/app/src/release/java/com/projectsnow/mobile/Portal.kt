package com.projectsnow.mobile

import android.content.Context
import android.os.Handler
import android.os.Looper
import android.webkit.CookieManager
import java.util.concurrent.Executor

/** Public start for both the visible and background renderer. The former
 * site grant is independent of login, consent and the account's records.
 * Do not open the legacy keystore, even if an old entry is unreadable. */
internal object Portal {
    const val SITE = "https://snow.xiaob.dev"
    private const val OLD_GATE = "__Host-snow-owner="

    fun client(activity: MainActivity): MobileDevice = InstalledApp(activity)

    fun beforeLoad(context: Context, worker: Executor, ready: (Boolean) -> Unit) {
        val ui = Handler(Looper.getMainLooper())
        worker.execute {
            val ok = runCatching {
                val manager = CookieManager.getInstance()
                val home = "$SITE/"
                fun hasGate() = manager.getCookie(home).orEmpty().split(';').any {
                    val value = it.trim()
                    value.startsWith(OLD_GATE) && value.length > OLD_GATE.length
                }
                if (hasGate()) {
                    manager.setCookie(home, OLD_GATE + "; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=0")
                    manager.flush()
                }
                !hasGate()
            }.getOrDefault(false)
            ui.post { ready(ok) }
        }
    }
}
