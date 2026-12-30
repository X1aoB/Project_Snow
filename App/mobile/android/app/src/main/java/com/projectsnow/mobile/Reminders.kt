package com.projectsnow.mobile

import android.app.AlarmManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

private const val CHANNEL = "snow.reminders"
private const val FIRST = 4600

internal fun Context.noticesAllowed(): Boolean {
    val service = getSystemService(NotificationManager::class.java)
    return service.areNotificationsEnabled() &&
        service.getNotificationChannel(CHANNEL)?.importance != NotificationManager.IMPORTANCE_NONE
}

internal fun Context.replaceReminders(times: List<Long>) {
    val alarms = getSystemService(AlarmManager::class.java)
    val now = System.currentTimeMillis()
    val allowed = if (noticesAllowed()) times.filter { it in (now + 1)..(now + 86400000L) } else emptyList()
    for (index in 0 until Policy.MAX_ALARMS) {
        val target = Intent(this, ReminderReceiver::class.java).putExtra("number", FIRST + index)
        val at = allowed.getOrNull(index)
        if (at == null) {
            val existing = PendingIntent.getBroadcast(this, FIRST + index, target,
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_NO_CREATE) ?: continue
            alarms.cancel(existing)
            existing.cancel()
        } else {
            val alarm = PendingIntent.getBroadcast(this, FIRST + index, target,
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
            // System-managed inexact alarms. No exact-alarm or background service privilege.
            alarms.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, alarm)
        }
    }
}

internal fun Context.clearNotices() {
    replaceReminders(emptyList())
    val manager = getSystemService(NotificationManager::class.java)
    for (id in FIRST - 1 until FIRST + Policy.MAX_ALARMS) manager.cancel(id)
}

internal fun Context.showNotice(reminder: Boolean, number: Int = FIRST - 1, ticket: String = "", sender: String = "") {
    if (!noticesAllowed()) return
    val manager = getSystemService(NotificationManager::class.java)
    manager.createNotificationChannel(NotificationChannel(CHANNEL, "消息和约定", NotificationManager.IMPORTANCE_DEFAULT))
    val open = PendingIntent.getActivity(this, number, Intent(this, MainActivity::class.java)
        .setAction("com.projectsnow.mobile.INBOX").putExtra("ticket", Policy.ticket(ticket))
        .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
    val label = sender.filterNot { it.isISOControl() || Character.getType(it) == Character.FORMAT.toInt() }.trim().take(32)
    val item = Notification.Builder(this, CHANNEL)
        .setSmallIcon(R.drawable.ic_notice)
        .setContentTitle(getString(R.string.app_name))
        .setContentText(when {
            reminder -> "和她约好的时间到了"
            label.isNotEmpty() -> label + "发来一条消息"
            else -> "你有一条新消息"
        })
        .setVisibility(Notification.VISIBILITY_PRIVATE)
        .setAutoCancel(true).setContentIntent(open).build()
    manager.notify(number, item)
}

class ReminderReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val index = intent.getIntExtra("number", -1)
        if (index in FIRST until FIRST + Policy.MAX_ALARMS) context.showNotice(true, index)
    }
}
