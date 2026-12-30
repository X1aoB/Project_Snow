package com.projectsnow.mobile

/**
 * One background interval of one live document. No persistent authority:
 * a replacement, return or changed account invalidates this chain. The next
 * link has to arrive from the same worker before its matching receipt.
 */
internal class LetterHandoff {
    private var scope: String? = null
    private var link: LetterPlan? = null
    private var released = false
    val requested get() = scope != null
    val waiting get() = requested && !released

    fun request(owner: String, plan: LetterPlan): Boolean {
        if (requested || owner.isEmpty() || plan.cancelled) return false
        scope = owner
        link = plan
        return true
    }

    fun release(owner: String?, plan: LetterPlan): Boolean {
        if (!waiting || scope != owner || plan != link) return false
        released = true
        return true
    }

    fun permits(owner: String?, plan: LetterPlan) = released && scope == owner && link == plan

    fun advance(owner: String?, old: LetterPlan, candidate: LetterPlan?, result: String) {
        if (!permits(owner, old)) return
        link = candidate?.takeIf {
            !it.cancelled && it.id != old.id && it.at > old.at && result in setOf("delivered", "skipped")
        }
    }

    fun clear() {
        scope = null
        link = null
        released = false
    }
}
