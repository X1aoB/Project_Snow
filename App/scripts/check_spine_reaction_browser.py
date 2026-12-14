"""Exercise the loopback mo.01 review with a fresh Chromium profile and raw WebGL pixels."""

import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright


FRAME_CHECK = """frames => frames.map(frame => {
  const seek = document.querySelector('#seek');
  seek.value = frame;
  seek.dispatchEvent(new Event('input'));
  const bytes = [...document.querySelectorAll('canvas')].map(canvas => {
    const gl = canvas.getContext('webgl'), data = new Uint8Array(canvas.width * canvas.height * 4);
    gl.readPixels(0, 0, canvas.width, canvas.height, gl.RGBA, gl.UNSIGNED_BYTE, data);
    return new Uint32Array(data.buffer);
  });
  if (bytes.some(p => p.length !== bytes[0].length)) throw Error('mismatched canvas dimensions');
  let body = 0, face = 0, visible = 0;
  for (let i = 0; i < bytes[0].length; i++) {
    if (bytes[1][i]) visible++;
    if (bytes[0][i] !== bytes[1][i]) body++;
    if (bytes[1][i] !== bytes[2][i]) face++;
  }
  return {frame, body, face, visible};
})"""

SPEECH_CHECK = """() => {
  const speaking=document.querySelector('#speaking'), seek=document.querySelector('#seek');
  const canvas=document.querySelectorAll('canvas')[2], gl=canvas.getContext('webgl');
  const at=(frame,talk) => {
    speaking.checked=talk;
    seek.value=frame; seek.dispatchEvent(new Event('input'));
    const pixels=new Uint8Array(canvas.width*canvas.height*4);
    gl.readPixels(0,0,canvas.width,canvas.height,gl.RGBA,gl.UNSIGNED_BYTE,pixels);
    return new Uint32Array(pixels.buffer);
  };
  const delta=[4,6,8,10,15,18].map(frame => {
    const a=at(frame,false), b=at(frame,true);
    let count=0; for(let i=0;i<a.length;i++) if(a[i]!==b[i]) count++;
    return count;
  });
  at(0,false);
  return delta;
}"""


PARTY_CHECK = """async () => {
  const {createApprovedSource} = await import('/modules/character-stage/approved-source.mjs');
  const {createWebGLRenderer} = await import('/modules/character-stage/webgl.mjs');
  const {default:spine} = await import('/spine-stage/spine-webgl-3.8.95.mjs');
  const index = await (await fetch('/candidate/index.json')).json();
  const ids = Object.keys(index.characters).slice(0,3), source = createApprovedSource();
  const canvas = document.createElement('canvas'), ac = new AbortController();
  canvas.style.cssText = 'width:768px;height:420px;display:block';
  document.body.append(canvas);
  const entries = await Promise.all(ids.map(async id => [id, await (await fetch('/candidate/'+index.characters[id].path)).json()]));
  const assets = await Promise.all(ids.map(id => source.loadAssets(id,1024,ac.signal)));
  const renderer = await createWebGLRenderer({canvas,spine,assets,gathering:true,reviewClock:true,
    reviewReaction:{...index,characters:Object.fromEntries(entries)},signal:ac.signal,onLost:()=>{}});
  try {
    const expressions = ['happy','angry','embarrassed'];
    for (const [i,id] of ids.entries()) await renderer.prepareReview(id,expressions[i],{stageMotion:'startle'});
    const gl = canvas.getContext('webgl');
    function paint(target,t) {
      renderer.draw(0,{paused:false,reviewTime:t,reviewPoseTime:.85+t,characters:ids.map((characterId,i)=>({
        characterId,expressionState:expressions[i],eventKey:'party',live:true,
        stageMotion:i===target?'startle':'none'
      }))},1);
      const bytes=new Uint8Array(canvas.width*canvas.height*4);
      gl.readPixels(0,0,canvas.width,canvas.height,gl.RGBA,gl.UNSIGNED_BYTE,bytes);
      return new Uint32Array(bytes.buffer);
    }
    const rows=[];
    for(let target=0;target<3;target++) {
      for(const t of [0,.2,1]) {
        const a=paint(-1,t), b=paint(target,t);
        const changed=[0,0,0], visible=[0,0,0];
        for(let i=0;i<a.length;i++) {
          const slot=Math.min(2,Math.floor((i%canvas.width)*3/canvas.width));
          if(a[i])visible[slot]++;
          if(a[i]!==b[i])changed[slot]++;
        }
        rows.push({target,t,changed,visible});
      }
    }
    return rows;
  } finally {renderer.dispose();ac.abort();source.dispose();canvas.remove();}
}"""


def wait_ready(page):
    page.wait_for_function("""() => document.querySelector('main')?.dataset.ready === 'true'
      || !document.querySelector('#retry')?.hidden""", timeout=60000)
    if page.locator("main").get_attribute("data-ready") != "true":
        raise RuntimeError(page.locator("#status").inner_text())


def select(page, field, value):
    if page.locator("#" + field).input_value() != value:
        page.select_option("#" + field, value)
        wait_ready(page)


def check(origin, output, author_reports=None):
    if urlsplit(origin).hostname not in ("127.0.0.1", "localhost"):
        raise ValueError("expected loopback review")
    output.mkdir(parents=True, exist_ok=False)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--enable-gpu", "--use-angle=d3d11"])
        context = browser.new_context(viewport={"width": 1000, "height": 700}, device_scale_factor=1)
        context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(
            (origin + "/", "blob:", "data:")) else route.abort())
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(origin)
        wait_ready(page)
        page.locator(".stages").evaluate("e => e.style.gridTemplateColumns='repeat(3, 256px)'")
        index = page.evaluate("async()=>await (await fetch('/candidate/index.json')).json()")
        report = {"schema": "snow.spine.reaction-pixels/1", "packageSha256": page.text_content("#hash"),
                  "reviewedByHuman": False, "rows": [], "party": [], "speech": [], "errors": errors}
        report_path = output / "frames.json"
        def save():
            report_path.write_text(json.dumps(report, indent=1), encoding="utf-8")

        marked = {}
        if author_reports:
            for file in author_reports.glob("*-motion_qa.json"):
                for row in json.loads(file.read_bytes())["items"]:
                    if row.get("flags") and row["state"] != "baseline":
                        t = row["bend_t"] if "弯出原画范围" in row["flags"] else row["tail_max_acc_t"]
                        marked[row["id"], file.name.split("-")[0], row["state"]] = round(t * 30)
        for char, ref in index["characters"].items():
            actor = page.evaluate("async path => (await (await fetch('/candidate/'+path)).json()).gameId", ref["path"])
            select(page, "actor", char)
            for exp in ("neutral", "happy", "embarrassed", "angry"):
                select(page, "expression", exp)
                for motion in index["motions"]:
                    select(page, "motion", motion)
                    frames = page.evaluate(FRAME_CHECK, [0, 7, 33])
                    row = {"characterId": char, "expression": exp, "motion": motion,
                           "donor": index["rules"][motion][exp]["standard"], "frames": frames}
                    report["rows"].append(row)
                    if (actor, exp, motion) in marked:
                        frame = marked[actor, exp, motion]
                        page.evaluate(FRAME_CHECK, [frame])
                        name = f"{actor}-{exp}-{motion}-frame{frame}.png"
                        page.locator(".stages").screenshot(path=output / name)
                        row["advisoryImage"] = name
                    if exp == "neutral" and motion == "startle":
                        delta = page.evaluate(SPEECH_CHECK)
                        report["speech"].append({"gameId": actor, "changedPixels": delta})
            save()

        select(page, "expression", "happy")
        select(page, "motion", "startle")
        page.evaluate(FRAME_CHECK, [7])
        page.locator(".stages").screenshot(path=output / "happy-startle.png")
        page.locator("#forward").click()
        assert page.locator("#seek").input_value() == "8"
        page.locator("#back").click()
        assert page.locator("#seek").input_value() == "7"
        page.locator("#note").fill("自动化临时浏览器；仅验证导出")
        page.locator("#revise").click()
        page.locator("#approve").click()
        with page.expect_download() as download:
            page.locator("#export").click()
        receipt = json.loads(download.value.path().read_bytes())
        assert len(receipt["decisions"]) == 1 and receipt["decisions"][0]["decision"] == "approved"
        assert receipt["packageSha256"] == report["packageSha256"]
        page.reload()
        wait_ready(page)
        assert "已审 1 项" in page.inner_text("#progress")
        report["receiptRoundTrip"] = True
        report["party"] = page.evaluate(PARTY_CHECK)
        save()
        browser.close()

    failures = []
    for row in report["speech"]:
        if bool(max(row["changedPixels"])) != (row["gameId"] not in ("007", "015")):
            failures.append(("speech", row["gameId"]))
    for row in report["rows"]:
        start, peak, end = row["frames"]
        if (start["body"] or start["face"] or end["face"] or end["body"] or not peak["body"]
                or bool(peak["face"]) != bool(row["donor"]) or any(f["visible"] < 100 for f in row["frames"])):
            failures.append((row["characterId"], row["expression"], row["motion"]))
    for row in report["party"]:
        for seat, delta in enumerate(row["changed"]):
            if bool(delta) != (seat == row["target"] and row["t"] == .2) or row["visible"][seat] < 100:
                failures.append(("party", row["target"], row["t"], seat))
    if failures or errors or len(report["rows"]) != 352:
        raise ValueError(f"{len(failures)} frame checks failed: {failures[:8]}; {errors}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", default="http://127.0.0.1:8890")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--author-reports", type=Path)
    args = parser.parse_args()
    check(args.origin.rstrip("/"), args.output, args.author_reports)
