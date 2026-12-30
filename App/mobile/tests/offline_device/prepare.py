"""Export a separate, synthetic Android OS test app. Never build it for distribution."""

import argparse
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1] / "android"


def replace(path: Path, original: str, replacement: str) -> None:
    text = path.read_text(encoding="utf-8")
    if text.count(original) != 1:
        raise ValueError(f"Expected exactly one marker in {path.name}")
    path.write_text(text.replace(original, replacement), encoding="utf-8")


def prepare(out: Path) -> None:
    if out.exists() or out.is_relative_to(SOURCE.parent):
        raise ValueError("Use a new, separate temporary build directory")
    out.mkdir(parents=True)
    for path in ("build.gradle", "gradlew.bat", "settings.gradle", "gradle.properties", "app/build.gradle"):
        (out / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SOURCE / path, out / path)
    for path in ("gradle", "app/src/main", "app/src/release"):
        shutil.copytree(SOURCE / path, out / path)
    app = out / "app"
    gradle = app / "build.gradle"
    src = app / "src"
    main = src / "main"
    release = src / "release"
    java = "java/com/projectsnow/mobile"
    replace(gradle, "applicationId 'com.projectsnow.mobile'", "applicationId 'com.projectsnow.mobile.a05qa'")
    replace(
        gradle,
        "release {\n            // Signed",
        "release {\n            signingConfig signingConfigs.debug\n            // Signed",
    )
    replace(main / "res/values/app.xml", ">小吉终端<", ">终端离线 QA<")
    replace(
        main / "AndroidManifest.xml",
        '<uses-permission android:name="android.permission.INTERNET"/>',
        '<uses-permission xmlns:tools="http://schemas.android.com/tools" '
        'android:name="android.permission.INTERNET" tools:node="remove"/>',
    )
    replace(
        release / "AndroidManifest.xml",
        '<uses-permission android:name="android.permission.REQUEST_INSTALL_PACKAGES" />',
        "",
    )
    replace(
        release / "AndroidManifest.xml",
        "<application>",
        """<application android:testOnly="true">
        <activity android:name=".NativeProbe" android:exported="true" />
        <receiver android:name=".ProbeReceiver" android:exported="false" />""",
    )
    for path in [gradle, *src.rglob("*.kt"), *src.rglob("*.js"), *src.rglob("*.xml")]:
        text = path.read_text(encoding="utf-8")
        if "snow.xiaob.dev" in text:
            path.write_text(text.replace("snow.xiaob.dev", "offline.invalid"), encoding="utf-8")
    shutil.copyfile(HERE / "fixture.html", release / "assets/fixture.html")
    shutil.copyfile(HERE / "NativeProbe.kt", release / java / "NativeProbe.kt")
    # The isolated test app does not possess a real grant or account.
    portal = release / java / "Portal.kt"
    original = portal.read_text(encoding="utf-8")
    start = original.index(
        "        val ui = Handler", original.index("    fun beforeLoad")
    )
    end = original.rindex("}")
    replace(
        portal,
        original[start:end],
        """        val manager = CookieManager.getInstance()
        manager.setCookie(SITE + "/", "__Host-snow_session=sns1_" + "Z".repeat(43) +
            "; Path=/; Secure; HttpOnly; Max-Age=7200") {
            manager.flush()
            ready(it)
        }
    }

    fun fixture(web: android.webkit.WebView) {
        android.util.Log.i("A05Evidence","load synthetic block=${web.settings.blockNetworkLoads}")
        val html = web.context.assets.open("fixture.html").bufferedReader().use { it.readText() }
        web.loadDataWithBaseURL(SITE + "/", html, "text/html", "UTF-8", SITE + "/")
    }

    fun fixtureResponse(context: Context): android.webkit.WebResourceResponse {
        return android.webkit.WebResourceResponse("text/html", "UTF-8",
            context.assets.open("fixture.html"))
    }

""",
    )
    replace(
        main / java / "MainActivity.kt",
        'initial.loadUrl(Policy.ORIGIN + if (inbox) "/#list" else "/")',
        "Portal.fixture(initial)",
    )
    replace(release / java / "LetterPage.kt", 'view.loadUrl(Policy.ORIGIN + "/")', "Portal.fixture(view)")
    activity = main / java / "MainActivity.kt"
    for page, ctx in [(release / java / "LetterPage.kt", "app"), (activity, "applicationContext")]:
        marker = (
            "override fun shouldInterceptRequest(view: WebView, request: "
            "WebResourceRequest): WebResourceResponse? {"
        )
        replace(
            page,
            marker,
            marker
            + """
                if (request.isForMainFrame) {
                    val data = request.url.scheme == "data"
                    val base = request.url.toString() == Portal.SITE + "/"
                    android.util.Log.i("A05Evidence","intercept data=$data expected=$base")
                    if (data) return null // Chromium's own inline HTML
                    if (base) return Portal.fixtureResponse("""
            + ctx
            + """)
                }""",
        )
        for suffix, info in [
            ("error: WebResourceError", "code=${error.errorCode}"),
            ("response: WebResourceResponse", "status=${response.statusCode}"),
        ]:
            if page != activity:
                suffix = suffix.replace("error: WebResource", "error: android.webkit.WebResource")
            marker = "request: WebResourceRequest, " + suffix + ") {"
            replace(
                page,
                marker,
                marker
                + '\n                android.util.Log.i("A05Evidence","error main=${request.isForMainFrame} '
                + info
                + '")',
            )
    marker = "override fun onPageStarted(view: WebView, url: String, favicon: Bitmap?) {"
    replace(
        activity,
        marker,
        marker
        + '\n                android.util.Log.i("A05Evidence","started valid=${Policy.local(url,true)}")',
    )
    marker = "override fun onPageFinished(view: WebView, url: String) {"
    replace(
        activity,
        marker,
        marker
        + """
                view.evaluateJavascript("[!!document.getElementById('chat-app'),!!window.SnowNative," +
                    "!!window.SnowPhone,!!window.SnowPhone?.letterAllowed]") {
                    android.util.Log.i("A05Evidence","end page,native,phone,letter=$it")
                }""",
    )
    # Only the synthetic provider is local. Real release tasks require a network.
    replace(release / java / "LetterSchedule.kt", ".setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)", "")
    replace(
        release / java / "InboxSession.kt",
        "val online = getSystemService(ConnectivityManager::class.java).activeNetwork != null",
        "val online = true",
    )
    # Only counters and timing, after the fixture's IndexedDB transaction
    # has committed. No notification extras, identities or content.
    for name, marker, mode, context in [
        ("LetterPage.kt", "LetterRun.arrived(this, inbox.deliver(message, inbox.owner))", "cold", "app"),
        (
            "InstalledApp.kt",
            'val posted = inbox.deliver(message, args.optString("owner", inbox.owner), reading)',
            "live",
            "activity",
        ),
    ]:
        replace(
            release / java / name,
            marker,
            'android.util.Log.i("A05Evidence", "idb-committed mode='
            + mode
            + " at=${System.currentTimeMillis()} bubbles=${message.bubbles} visible=${MessageJob.visible}"
            + " state=${InboxSession.state("
            + context
            + ')}")\n                '
            + marker,
        )
    replace(
        release / java / "PhoneInbox.kt",
        "if (posted.isFailure) return false",
        'android.util.Log.i("A05Evidence", "notify-ok=${posted.isSuccess} at=${System.currentTimeMillis()} '
        'prior=$previous total=$count")'
        "\n        if (posted.isFailure) return false",
    )
    replace(
        release / java / "LetterJob.kt",
        "schedule.complete(plan, state)",
        """schedule.complete(plan, state)
        android.util.Log.i("A05Evidence", "run-finished state=$state posted=$posted " +
            "next=${schedule.next != null} enabled=${schedule.enabled} at=${System.currentTimeMillis()}")""",
    )
    trace = 'android.util.Log.i("A05Evidence", "%s at=${System.currentTimeMillis()}")'
    for path, marker, stage in [
        ("LetterJob.kt", "val run = LetterRun(application)", "provider=job"),
        ("InboxSession.kt", "val task = LetterRun(application)", "provider=session"),
        ("LetterJob.kt", "if (running) return false", "start busy=$running visible=${MessageJob.visible}"),
        ("LetterJob.kt", "plan = expected", "owned"),
        ("LetterJob.kt", "val live = LetterPage.live", "loading"),
        ("LetterJob.kt", "if (live != null) {", "attach live=${live != null} ready=${live?.ready}"),
        ("LetterJob.kt", "if (active !== this || page !== target", "dispatch ready=${target.ready}"),
        ("LetterJob.kt", "submitted = true", "reserved"),
        ("LetterJob.kt", "val cold = LetterPage(WebView(app)", "select-worker"),
        (
            "LetterPage.kt",
            'LetterRun.documentReady(this)\n            }\n            "phoneLetterResult"',
            "release-accepted",
        ),
        ("LetterJob.kt", "if (active === this && !accepted)", "js-accepted=$accepted"),
        ("LetterSchedule.kt", "return scheduled", "scheduled=$scheduled atDue=${plan.at}"),
    ]:
        replace(release / java / path, marker, (trace % stage) + "\n            " + marker)
    replace(
        release / java / "LetterJob.kt",
        "Runnable { finish(if (submitted)",
        "Runnable { " + trace % "timeout submitted=$submitted" + "; finish(if (submitted)",
    )
    replace(
        release / java / "LetterPage.kt",
        'android.util.Log.i("A05Evidence", "release-accepted',
        "RecoveryProbe.released(app,plan)\n"
        '                android.util.Log.i("A05Evidence", "release-accepted',
    )
    status = release / java / "BackgroundReceiver.kt"
    replace(
        status,
        "forced = current.any { it.wasForceStopped() }",
        """forced = current.any { it.wasForceStopped() }
            val mode = when {
                current.isNotEmpty() -> "matched"
                starts.firstOrNull()?.pid == 0 -> "redacted"
                else -> "absent"
            }
            android.util.Log.i("A05Evidence","start-history=$mode forced=$forced")""",
    )
    replace(
        status,
        "if (reason != null) {",
        """val verdict = when {
            forced -> "forced"
            requested -> "requested"
            unidentifiedStop -> "unidentified"
            reason != null -> "missing"
            else -> "retained"
        }
        android.util.Log.i("A05Evidence","stop-verdict=$verdict")
        if (reason != null) {""",
    )
    replace(
        status,
        "BackgroundStatus(app).honorUserStop(intent.action == Intent.ACTION_MY_PACKAGE_REPLACED)",
        """if (intent.action == Intent.ACTION_BOOT_COMPLETED)
            android.util.Log.i("A05Evidence","boot-received")
        BackgroundStatus(app).honorUserStop(intent.action == Intent.ACTION_MY_PACKAGE_REPLACED)""",
    )
    # Distinguish the OS scheduler, renderer and local IndexedDB without
    # disclosing account data, text or the per-request capabilities.
    replace(
        portal,
        "fun fixture(web: android.webkit.WebView) {",
        r"""fun timing(raw: String): Boolean {
        if (!Regex("STEP:[a-z_]{1,32}").matches(raw)) return false
        android.util.Log.i("A05Evidence", raw + " at=" + System.currentTimeMillis())
        return true
    }

    fun fixture(web: android.webkit.WebView) {""",
    )
    replace(
        activity,
        "val page = epoch\n                    runCatching { receive(message.data.orEmpty())",
        """if (message.data == "STEP:reclaim_arm") RecoveryProbe.arm(applicationContext)
                    if (Portal.timing(message.data.orEmpty())) return@addWebMessageListener
                    val page = epoch
                    runCatching { receive(message.data.orEmpty())""",
    )
    replace(
        release / java / "LetterPage.kt",
        "private fun coldMessage(raw: String) {",
        """private fun coldMessage(raw: String) {
        if (Portal.timing(raw)) return""",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    prepare(parser.parse_args().destination.resolve())
