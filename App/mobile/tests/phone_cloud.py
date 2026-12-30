"""Synthetic local account. No account data, credentials or message bodies in results."""

import re
import secrets
from urllib.parse import urlsplit


def sync_cases(page, wait, invitation):
    requests = []
    checks = []
    run = page.evaluate

    def passed(label):
        checks.append(label)
        print("sync check", label, flush=True)

    def record(request):
        if urlsplit(request.url).path.startswith("/public/v2/records"):
            requests.append(request.method)

    page.on("request", record)
    run("""() => {
      window.cloudPhases=[];
      addEventListener("snow:phone-sync-status", e=>{
        if (Object.keys(e.detail).sort().join()!=="at,phase" ||
            !Number.isSafeInteger(e.detail.at) ||
            !["pending","syncing","synced","failed","paused","unavailable"].includes(e.detail.phase))
          throw Error("Unsafe status");
        cloudPhases.push(e.detail.phase);
      });
      SnowPhone.sync(false);
    }""")
    assert run("SnowPhone.requestSync('manual')")
    assert run("cloudPhases.at(-1)==='unavailable'")
    assert not requests
    passed("visitor manual sync does not opt in")
    if invitation:
        run("""() => {
          window.planPosts = [];
          const previous = SnowNative.postMessage;
          SnowNative.postMessage = message => {
            const {op,args} = JSON.parse(message);
            if (op === 'phoneScope') planPosts.push({scope:args.enabled});
            if (op === 'phoneInvitation') {
              if (Object.keys(args).join() !== "at" || !Number.isSafeInteger(args.at))
                throw Error("Private metadata");
              planPosts.push({at:args.at});
            }
            previous(message);
          };
        }""")
    run("localStorage.setItem('project-snow-public:tour:1', 'done')")
    register(page, invitation)
    if invitation:
        wait(
            "testUI.host.state.account?.signed_in && !testUI.host.state.changingAccount"
            " && !testUI.host.state.staleProactiveWorld"
        )
        assert run("!!testUI.host.state.account.records.enabled") == (invitation == "cloud")
        invitation_cases(page, wait, passed, invitation)
        return checks
    wait("testUI.host.state.account?.records?.enabled && testUI.host.state.cloud?.at>0")
    assert not run("events.some(e=>e.op==='phoneCursor')")
    passed("first pull while tracking is off")
    run("testUI.setAccount({...testUI.host.state.account})")
    run("SnowPhone.sync(true);SnowPhone.requestSync('permission')")
    wait("events.some(e=>e.op==='phoneCursor')")
    assert run("events.filter(e=>e.op==='phoneCursor').every(e=>e.keys.sort().join()==='cursor,owner')")
    passed("same session profile refresh and permission replay")
    run("testUI.go('page','me')")
    page.locator("#phone-sync").wait_for()
    wait("!document.querySelector('#phone-sync').disabled")
    before = requests.count("GET")
    page.locator("#phone-sync").click()
    wait("cloudPhases.includes('syncing') && cloudPhases.at(-1)==='synced'")
    page.wait_for_timeout(500)
    assert requests.count("GET") > before
    passed("visible manual control triggers actual pull")
    before = len(requests)
    run(
        "testUI.host.state.cloud.paused=true;testUI.featureEmit('cloud-changed',{});SnowPhone.requestSync('manual')"
    )
    page.wait_for_timeout(350)
    assert run("cloudPhases.at(-1)==='paused' && document.querySelector('#phone-sync').disabled")
    assert len(requests) == before
    passed("local record consent required")
    return checks


def register(page, invitation=None):
    run = page.evaluate
    run("""async () => {
      const {openLogin} = await testUI.loadOptionalModule("/ui/login.js");
      void openLogin(testUI.host,{mode:"register"});
    }""")
    dialog = page.locator("dialog[open]")
    dialog.get_by_role("textbox", name="邮箱").fill("sync-android@example.test")
    dialog.get_by_role("button", name="获取验证码").click()
    hint = dialog.get_by_text("本机预览不发邮件")
    hint.wait_for()
    dialog.get_by_role("textbox", name="6 位验证码").fill(re.search(r"\d{6}", hint.inner_text()).group())
    dialog.get_by_role("button", name="验证邮箱并继续").click()
    dialog.get_by_role("textbox", name="用户名").fill("androidTest")
    synthetic = secrets.token_urlsafe(18)
    for field in dialog.locator("input[type=password]").all():
        field.fill(synthetic)
    dialog.get_by_role("checkbox", name="我已阅读并同意").check()
    if invitation:
        dialog.get_by_role("checkbox", name="注册后自动同步聊天记录").set_checked(invitation == "cloud")
    dialog.locator("button[type=submit]").click()


def invitation_cases(page, wait, passed, kind):
    from tests.browser.site import KEY

    run = page.evaluate
    run("""async () => {
      const {host} = testUI;
      await host.saveUiPreferences({viewPreferences:{quietHours:{enabled:false}}},true);
      window.due = Date.now() + 6 * 60000;
      await host.saveFeatureState("letters_visit_v1", {nextAt:due});
      SnowPhone.sync(false);
    }""")
    assert run("planPosts.every(row=>!row.at)")
    passed("unqualified clock cancelled")
    run("void testUI.host.openConnect()")
    box = page.locator("dialog[open]")
    box.locator("input[type=password]").first.fill(KEY)
    box.get_by_role("button", name="接通", exact=True).click()
    box.wait_for(state="detached")
    wait("testUI.host.configured() && planPosts.some(row=>row.at===due)")
    assert run("""() => {
      planPosts.length=0; SnowPhone.sync(false);
      return [planPosts[0]?.scope, planPosts[1]?.at===due];
    }""") == [kind == "cloud", True]
    passed("account scope before confirmed invitation with " + kind)
    assert run("""async () => {
      planPosts.length=0;
      SnowPhone.pause();
      for (const hidden of [true,false]) {
        Object.defineProperty(document,"hidden",{value:hidden,configurable:true});
        document.dispatchEvent(new Event("visibilitychange"));
      }
      SnowPhone.resume();
      dispatchEvent(new Event("pageshow"));
      const times=planPosts.filter(row=>"at" in row);
      return times.length>=3 && times.every(row=>row.at===due) &&
        (await testUI.host.storeGet("app_state","letters_visit_v1")).nextAt===due;
    }""")
    passed("pause resume preserves deadline")
    run("""async () => {
      const {host} = testUI;
      const {letters} = await testUI.loadOptionalModule("/ui/news.js");
      const {proactive}=await host.features();
      window.nextDue = due + 90000;
      await host.saveFeatureState("letters_visit_v1", {nextAt:nextDue});
      await letters(host,proactive);
    }""")
    wait("planPosts.filter(row=>'at' in row).at(-1)?.at===nextDue")
    run("""async () => {
      const {setWriting}=await testUI.loadOptionalModule("/ui/news.js");
      await setWriting(testUI.host,false);
      SnowPhone.sync(false);
    }""")
    assert run("planPosts.filter(row=>'at' in row).at(-1)?.at===0")
    passed("changed plan supersedes original then preference withdraws it")
