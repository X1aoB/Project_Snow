package com.projectsnow.mobile

/** Gate the two *consecutive* unhandled home gestures on the UI thread. */
internal class HomeExit {
    private var first: Long? = null
    var visit = 0L
        private set

    fun reset() {
        visit++
        first = null
    }

    fun unhandled(now: Long): Boolean {
        val exit = first?.let { now - it in 0L until 2000L } == true
        first = if (exit) null else now
        return exit
    }
}
