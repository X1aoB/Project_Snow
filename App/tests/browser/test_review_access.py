"""End to end review login. Only in-process private routes and disposable accounts are used."""
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.snow_app.accounts.keys import KeyRing
from backend.snow_app.accounts.store import AccountStore
from backend.snow_app.world_circle import ADMIN_PREFIX, admin, moderation, reviewer
from backend.snow_app.world_circle import contracts as api
from tests.browser.site import Site
from tests.browser.test_account import SYNC, register
from tests.test_accounts_store import Clock
from tests.test_world_store import Player, synthetic_words


@pytest.fixture(scope="module")
def running_site(tmp_path_factory):
    root = tmp_path_factory.mktemp("review-accounts")
    with Site(root, world_circle_v1=True, world_review_v1=True,
              world_filter_path=synthetic_words(root)).running() as instance:
        yield instance


def private_case(site, suffix):
    settings = site.app.state.public_settings
    clock = Clock()
    clock.now = datetime.now(UTC) - timedelta(minutes=15)
    store = AccountStore(site.test_database, KeyRing(settings.account_keys), clock=clock)
    store.test_terms = settings.world_filter_path
    author = Player(store, "author" + suffix)
    reporter = Player(store, "reader" + suffix)
    reporter(moderation.report, api.Report(post_id=author.post("合成审核样本 " + suffix),
                                          reason="spam", text="核对合成举报"))
    app = FastAPI()
    admin.install(
        app,
        replace(settings, allow_insecure_dev=False),
        SimpleNamespace(engine=site.test_database),
        lambda _: pytest.fail("feedback credential not expected"),
    )
    return app


@pytest.mark.parametrize(("phone", "stall"), ((True, False), (False, False), (True, True)))
def test_my_review_requires_fresh_proof_and_console_locks_without_exposing_cases(
    visitor, site, chrome, phone, stall
):
    me = visitor(phone=phone)
    name = register(me)
    address = name + "@example.test"
    me.run(SYNC)
    accounts = AccountStore(site.test_database, KeyRing(site.app.state.public_settings.account_keys))
    accounts.appoint(address)
    main = me.page
    screen = "me" if phone else "account"
    me.run("await host.loadAccount(); host.go('page',value)", screen)
    main.locator(".pbody:visible").get_by_role(
        "heading", name="我的" if phone else "账号与记录", exact=True
    ).wait_for()
    assert not main.get_by_text("审核中心", exact=True).count()
    reviewer.owner_grant(accounts, address, action="grant")
    me.run("await host.loadAccount(); host.go('page',value)", screen)
    main.locator(".pbody:visible").get_by_text(
        "审核中心" if phone else "打开审核中心", exact=True
    ).first.click()
    panel = main.get_by_role("dialog", name="审核中心", exact=True)
    panel.get_by_text("验证身份并获取凭证", exact=True).click()
    verify = main.locator("dialog.login[open]")
    verify.get_by_text("邮箱密码", exact=True).click()
    verify.locator("input[type=password]").fill("test-" + name)
    verify.locator("button[type=submit]").click()
    code = panel.get_by_label("审核一次性凭证")
    code.wait_for()
    assert not main.get_by_text("核对合成举报").count()
    assert main.evaluate("document.documentElement.scrollWidth <= innerWidth")
    context = chrome.new_context()
    context.set_default_timeout(8000)
    origin = "http://localhost:19100"
    errors = []
    try:
        with TestClient(private_case(site, name), base_url=origin) as client:
            def private_only(route):
                request = route.request
                url = urlsplit(request.url)
                if (
                    url.netloc != "localhost:19100"
                    or not url.path.startswith(ADMIN_PREFIX + "/")
                    or url.query
                ):
                    errors.append("unexpected private route")
                    return route.abort()
                headers = {k: v for k, v in request.headers.items()
                           if k.lower() in ("content-type", "authorization", "origin")}
                reply = client.request(request.method, url.path, content=request.post_data, headers=headers)
                route.fulfill(status=reply.status_code, headers=dict(reply.headers), body=reply.content)

            context.route("**/*", private_only)
            console = context.new_page()
            console.on("pageerror", lambda _: errors.append("script error"))
            console.on("dialog", lambda dialog: dialog.accept())
            console.goto(origin + ADMIN_PREFIX + "/console")
            console.get_by_label("审核一次性凭证", exact=True).fill(code.input_value())
            console.get_by_text("打开审核队列", exact=True).click()
            console.get_by_text("合成审核样本 " + name, exact=True).first.wait_for()
            assert console.locator("#token").input_value() == ""
            assert console.evaluate("!localStorage.length && !sessionStorage.length && !document.cookie")
            assert not main.get_by_text("核对合成举报").count()
            # A sleeping phone can miss a timer. Once visible, it must not
            # leave a spent or expired pairing code available to copy.
            main.evaluate("""() => {
                const now = Date.now;
                Date.now = () => now() + 120001;
                try { document.dispatchEvent(new Event("visibilitychange")); }
                finally { Date.now = now; }
            }""")
            panel.get_by_text("凭证已到期", exact=False).wait_for()
            assert code.input_value() == ""
            if stall:
                # The loopback connection accepts a status request but never answers.
                # Accelerate only the local deadline, never the credential lifetime.
                console.evaluate("""() => {
                    const send = window.fetch.bind(window), later = window.setTimeout.bind(window);
                    window.setTimeout = (fn, ms, ...args) => later(fn, ms === 12000 ? 10 : ms, ...args);
                    window.fetch = (path, options) => {
                        if (path !== "./status") return send(path, options);
                        return new Promise((_, reject) => {
                            options.signal?.addEventListener("abort", () => {
                                window.reviewAborted = true;
                                reject(new DOMException("Timed out", "AbortError"));
                            }, {once:true});
                        });
                    };
                    document.dispatchEvent(new Event("visibilitychange"));
                }""")
                console.get_by_text("无法核实当前审核权限", exact=False).wait_for()
                assert console.evaluate("window.reviewAborted === true")
                assert not console.locator(".review-case").count()
                assert console.locator("#token").input_value() == ""
                assert not errors and not site.spent
                return
            panel.get_by_text("锁定审核台").click()
            panel.get_by_text("审核台已锁定", exact=False).wait_for()
            assert code.input_value() == ""
            console.get_by_text("刷新", exact=True).click()
            console.get_by_text("凭证失效", exact=False).wait_for()
            assert not console.locator(".review-case").count()
            assert not errors and not site.spent
    finally:
        context.close()


@pytest.mark.parametrize("issued", (False, True))
def test_removed_reviewer_cannot_leave_a_password_dialog_in_another_account(visitor, site, issued):
    me = visitor(phone=True)
    name = register(me)
    me.run(SYNC)
    accounts = AccountStore(site.test_database, KeyRing(site.app.state.public_settings.account_keys))
    address = name + "@example.test"
    accounts.appoint(address)
    reviewer.owner_grant(accounts, address, action="grant")
    me.run("await host.loadAccount(); host.go('page','me')")
    main = me.page
    main.locator(".pbody:visible").get_by_text("审核中心", exact=True).first.click()
    main.get_by_text("验证身份并获取凭证", exact=True).click()
    prompt = main.locator("dialog.login[open]")
    prompt.get_by_text("邮箱密码", exact=True).click()
    prompt.locator("input[type=password]").fill("test-" + name if issued else "synthetic-unsubmitted")
    if issued:
        prompt.locator("button[type=submit]").click()
        main.get_by_label("审核一次性凭证").wait_for()
    reviewer.owner_grant(accounts, address, action="revoke")
    # Native dialog.close() can queue the close event for a later frame.
    # Observe revocation itself, before the browser dispatches that event.
    # Only return booleans. Never return the code or an entered password.
    snapshot = me.run("""
        const password = document.querySelector('dialog.login[open] input[type=password]');
        const ticket = document.querySelector('[aria-label="审核一次性凭证"]');
        const entered = Boolean(password?.value), issued = Boolean(ticket?.value);
        let result;
        const stop = host.on("account-changed", () => {
            if (host.state.account?.world_review?.available || result) return;
            result = {
                entered, issued, erased: !password?.value && !ticket?.value,
                detached: !ticket?.isConnected, closed: !password?.closest("dialog[open]")
            };
        });
        try { await host.loadAccount(); return result; } finally { stop(); }
    """)
    assert snapshot == {
        "entered": not issued, "issued": issued, "erased": True, "detached": True, "closed": True,
    }
    main.locator("dialog.login").wait_for(state="detached")
    main.get_by_role("dialog", name="审核中心", exact=True).wait_for(state="hidden")
    assert not main.get_by_label("审核一次性凭证").count()
    assert not site.spent
