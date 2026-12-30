package com.projectsnow.mobile

import android.app.Activity
import android.app.AlarmManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.widget.Button
import org.json.JSONArray
import org.json.JSONObject
import java.util.UUID

/** Test-only action: terminate this standalone QA process once. Never
 * accepts another process, another package, a URL or any identifier. */
internal object RecoveryProbe {
    private var armed: LetterPlan? = null

    fun arm(context: Context) {
        if (context.packageName != "com.projectsnow.mobile.a05qa" ||
            context.applicationInfo.flags and android.content.pm.ApplicationInfo.FLAG_TEST_ONLY == 0 ||
            context.checkSelfPermission(android.Manifest.permission.INTERNET) ==
                android.content.pm.PackageManager.PERMISSION_GRANTED || !MessageJob.visible) return
        val schedule = LetterSchedule(context)
        armed = schedule.next?.takeIf { schedule.pending && schedule.validScope() }
        android.util.Log.i("A05Evidence","reclaim-armed=${armed != null}")
    }

    fun released(context: Context, plan: LetterPlan) {
        val expected = armed ?: return
        armed = null
        if (expected != plan) return
        val app = context.applicationContext
        android.os.Handler(android.os.Looper.getMainLooper()).postDelayed({
            val schedule = LetterSchedule(app)
            if (!MessageJob.visible && !LetterRun.running && schedule.validScope() &&
                schedule.next == expected && schedule.pending &&
                LetterPage.live?.handoff?.permits(schedule.scope,expected) == true &&
                expected.at > System.currentTimeMillis() + 5000L) {
                android.util.Log.i("A05Evidence","reclaim-self released=true pending=true")
                android.os.Process.killProcess(android.os.Process.myPid())
            } else android.util.Log.i("A05Evidence","reclaim-skipped")
        }, 2500)
    }
}

/** No WebView required. This manual path covers only the notification API. */
class NativeProbe : Activity() {
    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        val button = Button(this)
        setContentView(button)
        button.text = "20 秒后投递合成消息"
        button.setOnClickListener {
            if (android.os.Build.VERSION.SDK_INT >= 33 &&
                checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) != 0) {
                requestPermissions(arrayOf(android.Manifest.permission.POST_NOTIFICATIONS), 1)
                return@setOnClickListener
            }
            val inbox = PhoneInbox(this)
            inbox.scope(JSONObject().put("owner", "a".repeat(64))
                .put("actors", JSONArray().put(JSONArray().put("fixture").put("合成角色")))
                .put("quiet", JSONObject().put("enabled", false)))
            if (inbox.enable(true)) {
                BackgroundStatus(this).enable()
                val fire = PendingIntent.getBroadcast(this, 1, Intent(this, ProbeReceiver::class.java),
                    PendingIntent.FLAG_IMMUTABLE)
                getSystemService(AlarmManager::class.java).setAndAllowWhileIdle(
                    AlarmManager.RTC_WAKEUP, System.currentTimeMillis() + 20000, fire)
                button.text = "已安排，请切屏"
            }
        }
    }
}

class ProbeReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (BackgroundStatus(context).enabled) PhoneInbox(context).deliver(
            Arrival("thread", "fixture", "fixture", UUID.randomUUID().toString(), System.currentTimeMillis(), bubbles = 3),
            "a".repeat(64))
    }
}
