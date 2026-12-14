"""Exercise solo, face-to-gathering and real static fallback on the loopback product."""
import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright


def check(port,output):
    origin=f"http://127.0.0.1:{port}"
    report={"human_approval":False,"provider_calls":0}
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel="chrome")
        context=browser.new_context(viewport={"width":1280,"height":840},reduced_motion="no-preference")
        page=context.new_page()
        def local_only(route):
            url=urlsplit(route.request.url)
            if url.hostname and (url.hostname!="127.0.0.1" or url.port!=port):
                return route.abort()
            if url.path=="/local/voice/status":
                return route.fulfill(json={"available":False,"enabled":False,"blocked_reason":"voice_unavailable"})
            if url.path=="/local/voice/render":
                return route.abort()
            if route.request.method=="POST" and ("/chat/" in url.path or "/presence/arrival" in url.path or "/proactive/" in url.path):
                body=route.request.post_data_json
                if (body.get("chat") or body.get("summary") or body).get("model")!="snow-local-demo":
                    return route.abort()
            return route.continue_()
        context.route("**/*",local_only)
        page.goto(origin+"/phone-check.html",wait_until="domcontentloaded")
        page.get_by_role("button",name="知道了，继续").click(timeout=45000)
        for label in ("仅必要","暂不参与","不同意","跳过","先不填写"):
            button=page.get_by_role("button",name=label,exact=True)
            button.evaluate_all("(items) => items.find(el => el.checkVisibility())?.click()")
        modal=page.locator("#announcements-dialog")
        page.add_locator_handler(modal,lambda:modal.locator("[data-close-dialog]").first.click())
        # Exercise the manual recorder without assigning a human check result.
        recorder=page.get_by_role("button",name="检查记录",exact=True)
        recorder.click()
        with page.expect_download() as download:
            page.get_by_role("button",name="导出检查 JSON").click()
        review=json.loads(download.value.path().read_bytes())
        assert review["human_approval"] is False and set(review["checks"].values())=={"未检查"}
        report["manual_review_export"]=True
        page.get_by_role("button",name="回到产品").click()
        page.locator("#go-in-person").click(timeout=18000)
        page.locator("#confirm-presence-transition").click()
        page.locator("#scene-stage[data-spine-ready=true] canvas").first.wait_for(timeout=45000)
        report["solo_webgl"]=True
        page.locator("#stage-menu summary").click()
        page.get_by_role("button",name="邀请其他人聚会").click()
        page.get_by_role("heading",name="邀请其他人聚会").wait_for()
        assert "四次模型调用" in page.locator(".group-room").inner_text()
        original=page.locator('#character-list .character[aria-current="true"]').get_attribute("data-character")
        assert page.locator(f'.group-choices input[value="{original}"]').is_checked()
        for box in page.locator(".group-choices input:not(:checked)").all()[:2]:
            box.check()
        page.get_by_role("button",name="开始聚会").click()
        page.locator(".group-stage canvas").first.wait_for(timeout=45000)
        report["direct_gathering_webgl"]=True
        page.locator("#open-settings").click()
        page.locator("#spine-display-choice").uncheck()
        page.locator("#settings-dialog [data-close-dialog]").first.click()
        page.wait_for_function("!document.querySelector('.group-stage canvas')")
        page.locator(".group-stage img:not([hidden])").first.wait_for(timeout=15000)
        report["static_gathering"]=True
        page.get_by_role("button",name="结束聚会").click()
        assert page.locator("#chat-app").get_attribute("data-channel")=="in_person"
        assert page.locator('#character-list .character[aria-current="true"]').get_attribute("data-character")==original
        report["returned_to_inviter"]=True
        browser.close()
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(report)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port",type=int,default=8878)
    parser.add_argument("--result",type=Path,required=True)
    args=parser.parse_args()
    check(args.port,args.result)
