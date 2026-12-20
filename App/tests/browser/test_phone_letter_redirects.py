"""Use a real loopback destination to observe even early HTML preloads."""
from urllib.parse import urlsplit

import pytest

from tests.browser.test_phone_letter_worker import asleep, cold_start, prepared


def test_html_cannot_start_a_catalogue_fetch_before_the_worker_policy(visitor, site):
    me = visitor()
    page = me.context.new_page()
    seen = []
    page.on("request", lambda req: seen.append(urlsplit(req.url).path))
    page.route("**/*.js", lambda r: r.fulfill(content_type="text/javascript", body=""))
    page.route("**/*.mjs", lambda r: r.fulfill(content_type="text/javascript", body=""))
    page.goto(site.origin + "/", wait_until="load")
    assert not set(seen).intersection({"/public/v1/config", "/public/v1/characters"})
    page.unroute_all(behavior="wait")
    page.close()


@pytest.mark.parametrize("path,status", [("config", 302), ("characters", 307)])
def test_restricted_boot_never_follows_a_catalogue_redirect(visitor, site, path, status):
    me = visitor()
    page = me.context.new_page()
    source = site.origin + "/public/v1/" + path
    trap = site.origin + "/phone-redirect-trap"
    hit = []
    page.on("request", lambda req: hit.append(req.method) if req.url == trap else None)
    page.add_init_script("window.SnowPhone={letterWorker:true}")
    attempts = []

    def redirect(route):
        attempts.append(route.request.resource_type)
        route.fulfill(status=status, headers={"Location": trap, "Cache-Control": "no-store"})

    page.route(source, redirect)
    page.goto(site.origin + "/", wait_until="load")
    blocked = page.evaluate("""async path=>{
        const {takeBootRequest}=await import('/modules/first-screen.mjs');
        try { await takeBootRequest('/'+path); return false; }
        catch { return true; }
    }""", path)
    assert attempts and blocked and not hit
    page.unroute_all(behavior="wait")
    page.close()


@pytest.mark.parametrize("cold", [False, True], ids=["warm", "cold"])
@pytest.mark.parametrize("path,status", [("account", 302), ("proactive/schedule", 307), ("letters", 307)])
def test_the_worker_redirect_policy_reaches_real_same_origin_fetch(visitor, site, cold, path, status):
    # The trusted page is a virtual origin. Execute only the transport leg in a
    # loopback page so that even a browser-followed redirect cannot leave the
    # test server. No payload or request headers leave the original document.
    hit, attempts = [], []
    trap = site.origin + "/phone-redirect-trap"
    source = site.origin + "/phone-redirect-source"

    def routed(*args, **kwargs):
        me = visitor(*args, **kwargs)
        me.context.add_init_script("""{
            const original=window.fetch;
            window.fetch=async (url,options={})=>{
                if (window.trapPath && url===window.trapPath) {
                    const recovery=new Headers(options.headers).get('X-Snow-Recovery-Only');
                    return new Promise((resolve,reject)=>{
                        window.transport={options:[options.method||"GET",options.redirect||"follow",recovery],
                            finish:blocked=>blocked ? reject(new TypeError("network request failed")) : resolve(new Response("{}"))};
                    });
                }
                return original(url,options);
            };
        }""")
        return me

    me, plan = prepared(routed)
    if cold:
        cold_start(me, plan)
    else:
        asleep(me, "lock")
    transport = me.context.new_page()
    transport.route(site.origin + "/empty", lambda r: r.fulfill(content_type="text/html", body="<title>Network</title>"))
    transport.goto(site.origin + "/empty")
    transport.on("request", lambda r: hit.append(r.method) if r.url == trap else None)
    transport.route(source, lambda r: r.fulfill(status=status, headers={"Location": trap, "Cache-Control": "no-store"}))
    me.run("window.trapPath=value", "/public/v2/" + path)

    def arrive():
        assert me.run("return lettersProbe.ask(value)", plan)
        method, redirect, recovery = me.until("return window.transport?.options")
        attempts.append((method, redirect, recovery))
        blocked = transport.evaluate("""async ([url, method, redirect])=>{
            try { await fetch(url,{method,redirect,credentials:"omit"}); return false; }
            catch { return true; }
        }""", [source, method, redirect])
        me.run("window.transport.finish(value); delete window.transport", blocked)
        assert blocked
        return me.until("return lettersProbe.results[value]?.status", len(attempts) - 1)

    if path == "letters":
        assert arrive() == "unknown"
        assert arrive() == "unknown"
        assert attempts == [("POST", "error", None), ("POST", "error", "1")]
    else:
        assert arrive() == "unavailable"
        assert attempts == [("GET", "error", None)]
    assert not hit and not site.count("letter")
    assert not me.run("return !!lettersProbe.messages.length")
    transport.unroute_all(behavior="wait")
    transport.close()
    me.page.unroute_all(behavior="wait")
