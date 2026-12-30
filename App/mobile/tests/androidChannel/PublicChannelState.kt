package com.projectsnow.mobile

import android.content.Context

/** Public clients ignore even unreadable grants left behind by old installations. */
internal object ChannelState {
    fun run(test: () -> Unit) = test()
    fun expired(mock: LocalHttps, context: Context) {
        check(mock.gate.isEmpty())
        check(context.getSharedPreferences("personal-entry-v1", 0).edit().putString("entry", "unreadable").commit())
    }
    fun hasState(context: Context) =
        context.getSharedPreferences("personal-entry-v1", 0).getString("entry", null) == "unreadable"
}
