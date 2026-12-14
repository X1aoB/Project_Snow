"""Render an unpublished local draft in an intercepted, disposable browser.

Only the hashed draft objects, the on-disk renderer and its runtime module can
be loaded. No profile, chat service, remote requests, credentials or uploads.
"""
from __future__ import annotations

import argparse
import base64
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

if __package__:
    from . import build_local_wardrobe as build
else:
    import build_local_wardrobe as build


PROBE = r"""
async ({root, item, characterId}) => {
  const base = "/modules/character-stage/";
  const [{loadLook}, {createWebGLRenderer}, {default: spine}, {EXPRESSIONS, MOTIONS}] = await Promise.all([
    import(base+"wardrobe-source.mjs"), import(base+"webgl.mjs"), import("/runtime.mjs"), import(base+"model.mjs")
  ]);
  const ctl = new AbortController(), canvas = document.createElement("canvas");
  canvas.style.cssText = "display:block;width:1664px;height:1440px";
  document.body.replaceChildren(canvas);
  const asset = await loadLook(location.origin + root, item, characterId, 2048, ctl.signal);
  const renderer = await createWebGLRenderer({canvas, assets:[asset], spine, signal:ctl.signal, onLost() {}});
  const wait = ms => new Promise(resolve => setTimeout(resolve,ms));
  const draw = (dt, expressionState="neutral", eventKey="", stageMotion="none", speaking=false) => {
    renderer.draw(dt,{paused:false,characters:[{characterId, expressionState, eventKey, live:!!eventKey, stageMotion, speaking}]},1);
  };
  const require = (value, msg) => { if (!value) throw Error(msg); };
  const frame = document.createElement("canvas");
  const capture = (width,height) => {
    frame.width = width; frame.height = height;
    const ctx = frame.getContext("2d",{willReadFrequently:true});
    ctx.drawImage(canvas,0,0,width,height);
    return ctx;
  };
  function measure() {
    const ctx = capture(96,84), pixels = ctx.getImageData(0,0,96,84).data;
    let count=0, signature=1, minX=96, maxX=0, minY=84, maxY=0;
    for(let i=0;i<pixels.length;i+=4) {
      if(pixels[i+3]<64) continue;
      count++;
      const x=(i/4)%96,y=Math.floor(i/384);
      minX=Math.min(x,minX); maxX=Math.max(x,maxX);
      minY=Math.min(y,minY); maxY=Math.max(y,maxY);
      signature = (Math.imul(signature,31) + pixels[i] + pixels[i+2] + i) >>> 0;
    }
    require(count>200 && maxY-minY>30,"wardrobe_empty_frame");
    return {count,signature,minX,minY,maxX,maxY};
  }
  try {
    for (let i=0; i<100 && !renderer.inspect().animation[0].reactionReady; ++i) await wait(12);
    draw(.14);
    const neutral=measure(), first=renderer.inspect();
    require(first.animation[0].reactionReady,"wardrobe_reaction_not_ready");
    require(first.animation[0].mouthDisabled===!item.speaking,"wardrobe_mouth_policy");
    require(first.bounds.every(v=>Object.values(v).every(Number.isFinite)),"wardrobe_nonfinite_bounds");
    const still=canvas.toDataURL("image/webp",.97);
    capture(416,360);
    const thumbnail=frame.toDataURL("image/webp",.94);
    canvas.style.width="416px"; canvas.style.height="360px";
    await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
    draw(.32);
    const second=measure();
    draw(.43);
    require(second.signature!==measure().signature,"wardrobe_idle_stalled");
    const expressions={}, reactions={};
    for(const e of EXPRESSIONS) {
      draw(.3,e);
      const a=renderer.inspect().animation[0];
      require(a.expression===e,"wardrobe_expression_mismatch");
      const resting=measure();
      draw(.11,e,"talk-"+e,"none",true);
      const active=renderer.inspect(), talking=measure();
      const track=active.tracks[0][2]?.animation;
      if (item.speaking) require(track?.startsWith("xj_runtime_talk_"),"wardrobe_expression_speech_missing");
      if (!item.speaking) require(!track?.startsWith("xj_runtime_talk_"),"wardrobe_unbound_speech");
      draw(.15,e,"talk-"+e,"none",false);
      const released=renderer.inspect();
      require(!released.animation[0].speaking && released.animation[0].expression===e,"wardrobe_expression_release");
      require(!released.tracks[0][2]?.animation?.startsWith("xj_runtime_talk_"),"wardrobe_stale_lip_track");
      expressions[e]={...resting,talking:talking.signature,released:measure().signature};
    }
    for(const m of MOTIONS.slice(1)) {
      draw(.1,"neutral",m,m,true);
      const details=renderer.inspect(),a=details.animation[0];
      require(a.reactionBones && a.motion===m && a.speaking,"wardrobe_motion_mismatch");
      if (item.speaking) require(details.tracks[0][2]?.animation?.startsWith("xj_runtime_talk_"),"wardrobe_talk_missing");
      reactions[m]=measure();
      draw(.9,"neutral",m,m,false);
      require(!renderer.inspect().animation[0].speaking,"wardrobe_stuck_talk");
    }
    return {still,thumbnail, neutral, expressions, reactions, bounds:first.bounds[0], memory:first.memory?.total,
      geometry:first.geometryRegions[0], talk:item.speaking, idle:true, asset:item.asset.sha256};
  } finally {
    ctl.abort();
    renderer.dispose();
    canvas.remove();
  }
}
"""


def inspect_draft(stage: Path, version: str, *, only: str | None = None, software=False):
    build.REQUIRE(re.fullmatch(build.VERSION, version), "invalid wardrobe version")
    draft = build.assets.safe_path(build.ROOT, version + ".incomplete")
    raw = build.assets.read_checked(draft / "catalog.json")
    catalog = json.loads(raw)
    folder = draft / "frames"
    folder.mkdir(exist_ok=True)
    origin = "http://127.0.0.1:8971"
    root = "/_local/wardrobe/" + version + "/"
    app = build.APP / "public_frontend"
    stage_hash = json.loads((draft / "inputs.json").read_bytes())["stage"]
    build.REQUIRE(build.assets.digest((stage / "index.json").read_bytes()) == stage_hash, "wrong source stage")

    def route_request(route):
        url = urlsplit(route.request.url)
        path = url.path
        if not route.request.url.startswith(origin + "/") or url.query or route.request.method != "GET":
            return route.abort()
        if path == "/":
            return route.fulfill(body="<!doctype html><html><body></body></html>", content_type="text/html")
        if path == "/runtime.mjs":
            file = stage / "spine-webgl-3.8.95.mjs"
        elif re.fullmatch(r"/modules/character-stage/[a-z-]+\.mjs", path):
            file = build.assets.safe_path(app, path[1:])
        elif path.startswith(root) and re.fullmatch(build.OBJECT, path[len(root):]):
            file = build.assets.safe_path(draft / "public", path[len(root):])
        else:
            return route.abort()
        media = "text/javascript" if file.suffix == ".mjs" else "application/octet-stream"
        route.fulfill(path=file, content_type=media)

    with sync_playwright() as p:
        args = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"] if software else []
        browser = p.chromium.launch(headless=True, args=args)
        context = browser.new_context(viewport={"width": 1700, "height": 1480}, service_workers="block")
        context.route("**/*", route_request)
        page = context.new_page()
        page.goto(origin + "/")
        failed = []
        total = sum(len(looks) for looks in catalog["characters"].values())
        i = 0
        for cid, looks in catalog["characters"].items():
            for item in looks:
                i += 1
                key = item["id"]
                build.REQUIRE(re.fullmatch(r"look-[a-z0-9-]{1,36}", key), "invalid costume key")
                if only and only != key:
                    continue
                target = folder / (key + ".json")
                if target.exists():
                    previous = json.loads(target.read_bytes())
                    build.REQUIRE(previous["asset"] == item["asset"]["sha256"], "capture identity mismatch")
                    continue
                try:
                    proof = page.evaluate(PROBE, {"root": root, "item": item, "characterId": cid})
                    for part in ("still", "thumbnail"):
                        prefix, data = proof.pop(part).split(",", 1)
                        build.REQUIRE(prefix == "data:image/webp;base64", "no webp capture")
                        proof[part] = build.put(draft / "public", base64.b64decode(data, validate=True), "webp")
                    build.assets.write_new(target, build.assets.json_bytes(proof))
                    print(f"PASS {i}/{total} {key}", flush=True)
                except Exception as exc:
                    print(f"FAIL {i}/{total} {key} {str(exc)[:350]}", flush=True)
                    failed.append(key)
                    page.reload()
                    if len(failed) >= 3 and i <= 3:
                        break
            if len(failed) >= 3 and i <= 3:
                break
        browser.close()
        if failed:
            raise SystemExit(f"Failed {len(failed)} WebGL probes")
        if only and not (folder / (only + ".json")).is_file():
            raise SystemExit("No such look")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("version")
    parser.add_argument("--stage", type=Path, required=True)
    parser.add_argument("--only")
    parser.add_argument("--software", action="store_true")
    options = parser.parse_args()
    inspect_draft(options.stage.resolve(), options.version, only=options.only, software=options.software)
