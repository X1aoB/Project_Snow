"""Use a pinned, unmodified business module in the no-INTERNET test APK.

Only the disposable export gets fixture.html, a synthetic profile and the
response simulator. Never use with a real profile or the personal signing job.
"""

import argparse
import hashlib
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2]))


def build(dest, source, seed, sha, *, delayed=False):
    from prepare import prepare, replace

    from mobile.personal.pack import HASHED, ui_files

    if not re.fullmatch("[0-9a-f]{64}", sha):
        raise ValueError("invalid release")
    entry = "/app." + sha[:16] + ".js"
    ui = source / "public_frontend"
    index = (ui / "index.html").read_text(encoding="utf-8")
    assert index.count('<script type="module" src="' + entry + '"></script>') == 1
    assert hashlib.sha256((ui / entry[1:]).read_bytes()).hexdigest() == sha
    profile = (seed / "synthetic.json").read_bytes()
    identity = (seed / "source.txt").read_text("utf-8").strip().splitlines()
    assert identity[1] == hashlib.sha256(profile).hexdigest()
    prepare(dest)
    main = dest / "app/src/main"
    release = dest / "app/src/release"
    assets = release / "assets"
    app = dest / "app/build.gradle"
    java = "java/com/projectsnow/mobile/"
    # No real connection, even for a missing subresource. Keep the real URL
    # checks in original page and phone bridge code. Only synthetic cookies.
    for path in [app, *main.rglob("*.kt"), *release.rglob("*.kt"), *assets.rglob("*.js")]:
        text = path.read_text(encoding="utf-8")
        if "offline.invalid" in text:
            path.write_text(text.replace("offline.invalid", "snow.xiaob.dev"), encoding="utf-8", newline="\n")
    # Preserve the APK's physical script bytes even in a Windows export.
    checkout = HERE.parents[1] / "android/app/src/release/assets"
    for filename in ("letter.js", "phone.js", "phone.css"):
        assert (assets / filename).read_bytes() == (checkout / filename).read_bytes()
    replace(app, "com.projectsnow.mobile.a05qa", "com.projectsnow.mobile.a05web")
    replace(app, "def frontEntry = ''", "def frontEntry = '" + entry + "'")
    replace(main / "res/values/app.xml", ">终端离线 QA<", ">终端离线 Web QA<")
    for page, ctx in [
        (main / java / "MainActivity.kt", "applicationContext"),
        (release / java / "LetterPage.kt", "app"),
    ]:
        replace(
            page,
            "if (request.isForMainFrame) {\n                    val data =",
            """if (!request.isForMainFrame) {
                    val result = ResidentAssets("""
            + ctx
            + """.assets).response(request)
                    if (request.url.path == BuildConfig.PACK_ENTRY) android.util.Log.i(
                        "A05Evidence", "exact-entry=${result != null}")
                    return result ?: WebResourceResponse("text/plain","UTF-8",403,"Denied",emptyMap(),
                        "".byteInputStream())
                }
                if (request.isForMainFrame) {
                    val data =""",
        )
    activity = main / java / "MainActivity.kt"
    # A separate, optional WebView test double holds just the real marker
    # callback. It never manufactures the result or delays the UI thread.
    replace(activity, "web = WebView(this)", "web = Portal.activityView(this)")
    replace(
        activity,
        "waitingPage = page",
        'waitingPage = page\n                        android.util.Log.i("A05Evidence","STEP:slow_cover")',
    )
    replace(
        activity,
        "loaded = true\n        cover.visibility",
        'loaded = true\n        android.util.Log.i("A05Evidence","STEP:startup_open")\n'
        "        cover.visibility",
    )
    replace(
        activity,
        "val page = epoch\n                    runCatching { receive(message.data.orEmpty())",
        """val page = epoch
                    if (Portal.signal(message.data.orEmpty())) return@addWebMessageListener
                    runCatching { receive(message.data.orEmpty())""",
    )
    page = release / java / "LetterPage.kt"
    replace(
        page,
        "private fun coldMessage(raw: String) {",
        """private fun coldMessage(raw: String) {
        if (Portal.signal(raw)) return""",
    )
    replace(
        release / java / "Portal.kt",
        "fun fixture(web: android.webkit.WebView) {",
        r"""fun activityView(context: Context): android.webkit.WebView {
        val delay = context.assets.open("fixture.html").bufferedReader().use {
            it.readText().contains("<meta name=\"qa-slow-start\" content=\"yes\">")
        }
        if (!delay) return android.webkit.WebView(context)
        return object : android.webkit.WebView(context) {
            override fun evaluateJavascript(script: String, callback: android.webkit.ValueCallback<String>?) {
                if (script != "!!document.getElementById('chat-app')" || callback == null) {
                    super.evaluateJavascript(script, callback)
                    return
                }
                val started = android.os.SystemClock.elapsedRealtime()
                android.util.Log.i("A05Evidence","STEP:slow_start")
                super.evaluateJavascript(script) { actual ->
                    val elapsed = android.os.SystemClock.elapsedRealtime() - started
                    Handler(Looper.getMainLooper()).postDelayed({
                        val ms = android.os.SystemClock.elapsedRealtime() - started
                        android.util.Log.i("A05Evidence","STEP:slow_return ms=$ms real=${actual == "true"}")
                        callback.onReceiveValue(actual)
                    }, (32000L-elapsed).coerceAtLeast(0L))
                }
            }
        }
    }

    fun signal(raw: String): Boolean {
        if (!Regex("QA:[a-z_]{1,32}").matches(raw) &&
            !Regex("STATE:(return|native|resume|freeze|visibility|room):[0-9]{1,8}:[0-9]{13}:[01]:[01]:" +
                "(x|[0-9]{1,4}):(x|[0-9]{1,4}):[0-9]{1,10}").matches(raw)) return false
        android.util.Log.i("A05Evidence", raw)
        return true
    }

    fun fixture(web: android.webkit.WebView) {
        check(web.settings.blockNetworkLoads)
        web.setNetworkAvailable(true) // synthetic transport only, does not change device networking""",
    )
    script = (HERE / "page.js").read_text("utf-8")
    script = script.replace("__LOCAL_PROFILE__", profile.decode("utf-8").replace("</", "<\\/"))
    script = script.replace("__LOCAL_APP__", entry)
    html = re.sub(
        r'<script [^>]*></script>|<link [^>]*?rel="(?:canonical|modulepreload|preload)"[^>]*>', "", index
    )
    html = html.replace(
        "<head>",
        '<head><meta http-equiv="Content-Security-Policy" content="'
        "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; connect-src 'self'; worker-src 'none'; frame-src 'none'; "
        "object-src 'none'; base-uri 'none'; form-action 'none'" + '">',
    )
    html = html.replace(
        "</body>",
        '<button style="position:fixed;z-index:2147483647;top:42px;left:16px;min-height:52px;'
        'padding:8px;background:white;color:black" id="qa-open">离线验证</button><script>'
        + script
        + "</script></body>",
    )
    if delayed:
        html = html.replace("<head>", '<head><meta name="qa-slow-start" content="yes">', 1)
    (assets / "fixture.html").write_text(html, encoding="utf-8")
    manifest = {"assets": {}, "scene_assets": {}}
    for prefix, root in [
        ("/", ui),
        ("/shared/", source / "frontend/shared"),
        ("/assets/immersive/", source / "frontend/assets/immersive"),
    ]:
        for path in root.rglob("*"):
            url = prefix + path.relative_to(root).as_posix()
            if path.is_file() and HASHED.fullmatch(url):
                manifest["assets"][url] = url
    paths = []
    for _, url, data in ui_files(source, manifest):
        target = assets / "resident" / url[1:]
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_bytes(data)
        paths.append(url)
    assert entry in paths
    assert not re.search(
        r'<uses-permission android:name="android.permission.INTERNET"',
        (main / "AndroidManifest.xml").read_text("utf-8"),
    )
    print("entry", entry, sha, "files", len(paths))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("seed", type=Path)
    parser.add_argument("sha")
    parser.add_argument("--delay-start", action="store_true")
    args = parser.parse_args()
    build(args.dest.resolve(), args.source.resolve(), args.seed.resolve(), args.sha, delayed=args.delay_start)
