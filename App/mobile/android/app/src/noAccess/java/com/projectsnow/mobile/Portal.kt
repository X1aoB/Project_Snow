package com.projectsnow.mobile

import android.content.Context
import java.util.concurrent.Executor

/** These builds have no owner enrollment, keystore or access to a personal session. */
internal object Portal {
    fun client(activity: MainActivity): MobileDevice? = null
    fun beforeLoad(context: Context, worker: Executor, ready: (Boolean) -> Unit) = ready(true)
}
