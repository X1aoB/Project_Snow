"""Verify the product on loopback in a new browser profile. Never sends a real key."""
import argparse
import hashlib
import json
from pathlib import Path
import secrets
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


def wait_for_composer(page, *, phase, code=""):
    page.wait_for_function("""([phase, code]) => {
      const status = document.querySelector('.group-room .group-request-status');
      const send = document.querySelector('.group-room .group-composer [type=submit]');
      return status?.dataset.phase === phase && (status.dataset.errorCode || '') === code
        && send && !send.disabled && !document.querySelector('.group-notice')?.textContent.includes('正在输入');
    }""", arg=[phase,code])


def group_receipt(page, request_id):
    # Chrome may discard a completed SSE response body. Read the same durable
    # receipt and ordered rows that the application reopens for this request.
    return page.evaluate("""async id => {
      const read = req => new Promise((ok, fail) => {req.onsuccess=()=>ok(req.result);req.onerror=()=>fail(req.error)});
      const db = await read(indexedDB.open('project-snow-public-groups', 1));
      try {
        const tx = db.transaction(['group_records','group_messages'], 'readonly');
        const [record, rows] = await Promise.all([read(tx.objectStore('group_records').get(id)),
                                                  read(tx.objectStore('group_messages').getAll())]);
        return {phase:record.phase, stopped:!!record.stopped, protocol:record.snapshot.envelope.protocol,
                usage:record.usage, speakers:rows.filter(r=>r.requestId===id && r.role==='character')
                  .sort((a,b)=>a.utteranceIndex-b.utteranceIndex).map(r=>r.characterId)};
      } finally {db.close();}
    }""",request_id)


def mention_members(page, names):
    composer = page.locator(".group-composer")
    for name in names:
        composer.get_by_role("textbox",name="群消息").fill("@"+name)
        # Enter submits a new round when the suggestion list is closed.
        # Clicking the named option can only select the intended member.
        composer.get_by_role("option",name=name,exact=True).click()
        expect(composer.get_by_role("button",name="取消提及"+name,exact=True)).to_be_visible()
    expect(composer.locator(".group-draft-chips button")).to_have_count(len(names))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port",type=int,default=8876)
    parser.add_argument("--result",type=Path,required=True)
    parser.add_argument("--runtime-root",type=Path,default=Path(__file__).resolve().parents[1]/"runtime")
    args=parser.parse_args()
    origin=f"http://127.0.0.1:{args.port}"
    report={"human_approval":False,"model_calls":0}
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel="chrome",headless=True)
        context=browser.new_context(viewport={"width":1280,"height":800},reduced_motion="reduce")
        def guard(route):
            url = urlsplit(route.request.url)
            if url.hostname and (url.hostname != "127.0.0.1" or url.port != args.port):
                return route.abort()
            if url.path=="/local/voice/status":
                return route.fulfill(json={"available":False,"enabled":False,"blocked_reason":"voice_unavailable"})
            if url.path=="/local/voice/render":
                return route.abort()
            if route.request.method == "POST" and any(s in url.path for s in ("/chat/", "/presence/arrival","/proactive/")):
                body=route.request.post_data_json
                data=body.get("chat") or body.get("summary") or body
                if data.get("model") != "snow-local-demo":
                    return route.abort()
            return route.continue_()
        context.route("**/*",guard)
        page=context.new_page()
        errors=[]
        page.on("pageerror",lambda e: errors.append(type(e).__name__))
        page.goto(origin,wait_until="domcontentloaded")
        page.get_by_role("button",name="知道了，继续").click(timeout=45000)
        page.get_by_text("新建群聊",exact=True).wait_for()
        for close in ("仅必要","暂不参与","不同意","跳过","先不填写"):
            optional=page.get_by_role("button",name=close,exact=True)
            optional.evaluate_all("(items) => items.find(el => el.checkVisibility())?.click()")
        announcements=page.locator("#announcements-dialog")
        page.add_locator_handler(announcements,lambda:announcements.locator("[data-close-dialog]").first.click())
        report["roster"]=page.evaluate("""async()=>{const r=await (await fetch('/public/v1/characters')).json();
          return {members:r.characters.length,avatars:r.characters.filter(c=>c.avatar?.src).length,
          portraits:r.characters.filter(c=>c.expression_manifest_url).length}}""")
        assert report["roster"]=={"members":22,"avatars":22,"portraits":22}
        assert page.locator("#local-preview-mode").inner_text()=="演示"
        page.locator("#message-input").fill("我喜欢热可可。")
        with page.expect_response(lambda r:"/chat/stream" in r.url and "/group/" not in r.url) as single:
            page.locator("#send-message").click()
        if single.value.status!=200:
            try:
                code=single.value.json().get("detail",{}).get("code")
            except ValueError:
                code="internal_error"
            raise RuntimeError(f"single demo returned {single.value.status} ({code})")
        page.locator("#timeline .message.assistant").first.wait_for(timeout=12000)
        report["demo_single_status"]=200
        if "/public/v2/" in single.value.url:
            request_id = single.value.request.post_data_json["chat"]["request_id"]
            page.wait_for_function("""async id => {
              const read=req=>new Promise((ok,fail)=>{req.onsuccess=()=>ok(req.result);req.onerror=()=>fail(req.error)});
              const db=await read(indexedDB.open('project-snow-public', 4));
              try {
                const rows=await read(db.transaction('app_state').objectStore('app_state').getAll());
                return rows.some(r=>r.memories?.some(m=>m.proof && m.memory?.source_request_id===id));
              } finally {db.close();}
            }""",arg=request_id)
            report["demo_single_memory"]=True
        page.get_by_text("新建群聊",exact=True).first.click()
        page.get_by_role("textbox",name="群名",exact=True).fill("本机验证")
        for name in ("芙提雅","米娅","里芙"):
            page.get_by_role("checkbox",name=name,exact=True).check()
        page.locator(".group-editor").get_by_role("button",name="保存").click()
        box=page.locator(".group-composer textarea")
        box.fill("你好。")
        with page.expect_response(lambda r:"/public/v2/group/chat/stream" in r.url,timeout=15000) as reply:
            page.locator(".group-composer").get_by_role("button",name="发送",exact=True).click()
        if reply.value.status!=200:
            detail=reply.value.json().get("detail",{});raise RuntimeError("demo group: "+str(detail.get("code")))
        page.locator('.group-request-status[data-phase="committed"]').wait_for(state="attached",timeout=18000)
        report["demo_group_status"]=reply.value.status
        report["demo_reply_count"]=page.locator(".group-room .group-message.assistant").count()
        assert 1 <= report["demo_reply_count"] <= 2
        page.get_by_text("搜索全部聊天",exact=True).click()
        page.get_by_role("searchbox",name="关键词").fill("你好")
        hit=page.locator(".communicator-search div button")
        hit.filter(has_text="本机验证").first.click()
        page.wait_for_function("Boolean(document.activeElement?.dataset.messageId)")
        report["search_anchor"]=page.evaluate("Boolean(document.activeElement?.dataset.messageId)")
        assert report["search_anchor"]
        def demo_round(text, status):
            box.fill(text)
            with page.expect_response(lambda r:r.url.endswith("/public/v2/group/chat/stream")
                                      and r.request.headers.get("x-snow-recovery-only")!="1"
                                      and any(b.get("text")==text for b in r.request.post_data_json["chat"]["content_blocks"])) as event:
                page.locator(".group-composer").get_by_role("button",name="发送",exact=True).click()
            assert event.value.status == status, (text,event.value.status)
            return event.value
        demo_round("演示未完",200)
        wait_for_composer(page,phase="committed")
        expect(page.locator(".group-notice")).to_contain_text("本轮未完")
        demo_round("演示失败",422)
        wait_for_composer(page,phase="failed",code="generation_validation")
        expect(page.locator(".group-request-status")).to_contain_text("没有回复成功")
        demo_round("演示限流",429)
        wait_for_composer(page,phase="failed",code="rate_limit_exceeded")
        demo_round("演示恢复",409)
        page.locator('.group-request-status[data-error-code="request_in_progress"]').wait_for()
        with page.expect_response(lambda r:r.url.endswith("/public/v2/group/chat/stream")) as recovery:
            page.get_by_role("button",name="核对结果",exact=False).first.click()
        assert recovery.value.status==200
        assert recovery.value.request.headers.get("x-snow-recovery-only")=="1"
        wait_for_composer(page,phase="committed")
        report["demo_scenarios"]={"partial":200,"failure":422,"rate_limit":429,"uncertain":409,"recovered":200}
        # A new text group has six independently addressable members on the
        # actual product page. Use the composer chips, not a synthetic payload.
        page.get_by_role("button",name="新建群聊",exact=True).first.click()
        names = ["米娅","芙提雅","里芙","恩雅","妮塔","琴诺"]
        ids = page.evaluate("""async()=>Object.fromEntries((await (await fetch('/public/v1/characters')).json())
          .characters.map(c=>[c.display_name,c.character_id]))""")
        expected = [ids[name] for name in names]
        form = page.locator(".group-editor")
        form.get_by_role("textbox",name="群名").fill("六人轮流发言")
        for name in names:
            form.get_by_role("checkbox",name=name,exact=True).check()
        assert sorted(form.locator("input:checked").evaluate_all("inputs=>inputs.map(i=>i.value)")) == sorted(expected)
        form.get_by_role("button",name="保存").click()
        header = page.locator(".group-room-header")
        expect(header.get_by_role("heading")).to_have_text("六人轮流发言")
        expect(header).to_contain_text("6 位成员")
        mention_members(page,names)
        six = demo_round("大家依次回一句吧。",200)
        actual_request = six.request.post_data_json["chat"]
        assert actual_request["mentions"] == expected, [expected.index(cid) if cid in expected else -1 for cid in actual_request["mentions"]]
        group = actual_request["request_id"]
        for index,name in enumerate(names):
            row = page.locator(f'.group-message.assistant[data-message-id="{group}:{index}"]')
            row.wait_for()
            assert name in row.locator("header").inner_text()
        wait_for_composer(page,phase="committed")
        committed = group_receipt(page,group)
        assert committed["phase"]=="committed" and committed["protocol"]=="public-group-chat-v2"
        assert committed["usage"]["provider_calls"]==0 and committed["usage"]["calls"]==[]
        assert committed["speakers"]==expected
        report["six_mentions"] = {"requested":6,"displayed_in_order":6,"persisted_in_order":6,"production_roster":names}
        mention_members(page,names)
        pending = demo_round("大家轮流说说看。",200).request.post_data_json["chat"]
        assert pending["mentions"] == expected
        rid = pending["request_id"]
        page.locator(f'.group-message.assistant[data-message-id="{rid}:0"]').wait_for()
        with page.expect_response(lambda r:r.url.endswith("/public/v2/group/chat/stop")) as stop:
            page.get_by_role("button",name="停止本轮").click()
        result=stop.value.json()
        assert stop.value.ok and result["request_id"]==rid and result["disposition"]=="stopped"
        assert 1 <= len(result["utterances"]) < len(expected)
        assert result["usage"]["provider_calls"]==0
        wait_for_composer(page,phase="committed")
        expect(page.locator(".group-request-status")).to_contain_text("已停止")
        speakers = [u["character_id"] for u in result["utterances"]]
        assert speakers == expected[:len(speakers)]
        saved = group_receipt(page,rid)
        assert saved["stopped"] and saved["speakers"] == speakers and saved["usage"]==result["usage"]
        expect(page.locator(f'.group-message.assistant[data-message-id^="{rid}:"]')).to_have_count(len(speakers))
        report["stopped_round"]={"requested":len(pending["mentions"]),"retained":len(speakers),
                                 "same_request_persisted":True,"provider_calls":0}
        # Only credential issuance is exercised. The mock string is never submitted to a provider.
        canary="synthetic-review-"+secrets.token_hex(24)
        page.locator("#open-settings").click()
        page.locator("#api-key").fill(canary)
        model_input=page.locator("#model-id")
        if not model_input.is_visible():
            page.locator("#toggle-advanced-model").click()
        model_input.fill("synthetic-no-provider-traffic")
        with page.expect_response(lambda r:r.url.endswith("/public/v1/byok/session")) as issuance:
            page.locator("#save-model").click()
            notice=page.locator(".credential-retention-modal[open]")
            if page.locator("#credential-retention").input_value()=="7d":
                notice.locator('input[type="checkbox"]').check()
                notice.locator("[data-retention-confirm]").click()
        assert issuance.value.status==200,issuance.value.status
        page.locator("#settings-dialog").wait_for(state="hidden")
        assert "真实生成" in page.locator("#local-preview-mode").inner_text()
        report["canary_issuance_status"]=issuance.value.status
        report["browser_errors"]=errors
        assert not errors
        context.close();browser.close()
    marker=canary.encode()
    files=total=0
    for path in args.runtime_root.resolve(strict=True).rglob("*"):
        if not path.is_file():
            continue
        try:
            with path.open("rb") as handle:
                tail=b""
                while chunk:=handle.read(1024*1024):
                    if marker in tail+chunk:
                        raise AssertionError("plaintext canary found in runtime")
                    total += len(chunk)
                    tail=chunk[-len(marker):]
                files += 1
        except FileNotFoundError:
            continue
    assert files > 0
    report["scanned_runtime_files"]=files
    report["scanned_runtime_bytes"]=total
    report["canary_sha256"]=hashlib.sha256(marker).hexdigest()
    report["canary_plaintext_matches"]=0
    args.result.parent.mkdir(parents=True,exist_ok=True)
    args.result.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(report)


if __name__=="__main__":
    main()
