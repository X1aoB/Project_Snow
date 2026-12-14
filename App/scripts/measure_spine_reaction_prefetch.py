"""Local-only rehearsal of a three-actor review renderer with a warm fourth actor."""
from argparse import ArgumentParser
import json
from pathlib import Path
import threading

from playwright.sync_api import sync_playwright

from serve_spine_reaction_review import server_for


PROBE = """async () => {
  const {createApprovedSource} = await import('/modules/character-stage/approved-source.mjs');
  const {verifiedBytes} = await import('/modules/character-stage/resources.mjs');
  const {createWebGLRenderer} = await import('/modules/character-stage/webgl.mjs');
  const {monitorTaskFairness} = await import('/modules/character-stage/task-fairness.mjs');
  const {default:spine} = await import('/spine-stage/spine-webgl-3.8.95.mjs');
  const index = await (await fetch('/candidate/index.json')).json();
  const {packageSha256} = await (await fetch('/review-package.json')).json();
  const ids = Object.keys(index.characters), source = createApprovedSource(), controller = new AbortController();
  const signal = controller.signal, data = {}, assets = new Map();
  const root = new URL('/candidate/', location.origin).href;
  async function load(id) {
    const [approved, candidate] = await Promise.all([
      source.loadAssets(id, 1024, signal), verifiedBytes(root, index.characters[id], signal)
    ]);
    assets.set(id, approved);
    data[id] = JSON.parse(new TextDecoder().decode(candidate));
  }
  let visible = ids.slice(0,3);
  let renderer, animation = null, error = null, slowestWork = null;
  const canvas = document.querySelector('canvas');
  const rows = [];
  let reactionStart = 0, last = performance.now();
  function draw(now) {
    const time = (now - reactionStart) / 1000;
    const characters = visible.map((characterId,i) => ({
      characterId, expressionState:'neutral', reactionVariant:'standard',
      stageMotion:i===2?'startle':'none', live:i===2, eventKey:i===2?'speak':null
    }));
    renderer.draw(Math.min(.1, (now-last)/1000), {characters, paused:false, reviewTime:time, reviewPoseTime:.85+time}, 1);
    last=now;
  }
  function animate(now) {
    try { draw(now); animation=requestAnimationFrame(animate); }
    catch (e) { error=e; }
  }
  try {
    await Promise.all(visible.map(load));
    renderer=await createWebGLRenderer({canvas,spine,signal,assets:visible.map(id=>assets.get(id)),gathering:true,
      onPreparation(row){if (!slowestWork || row.ms>slowestWork.ms) slowestWork={label:row.label,ms:row.ms};},
      onLost(){error=Error('context lost');},reviewClock:true,reviewReaction:{rules:index.rules,characters:data}});
    reactionStart=performance.now();
    animation=requestAnimationFrame(animate);
    for (let i=0; i<ids.length; i++) {
      const fourth=ids[(i+3)%ids.length];
      const warmProbe=monitorTaskFairness();
      const prefetchAt=performance.now();
      await load(fourth);
      const fetchMs=performance.now()-prefetchAt;
      slowestWork=null;
      const prewarmed=await renderer.prepareAsset(assets.get(fourth));
      const prep=warmProbe.stop();
      const prefetchWallMs=performance.now()-prefetchAt;
      if (!prewarmed || renderer.inspect().warmCharacterId!==fourth) throw Error('fourth actor was not prewarmed: '+fourth);
      const next=[...visible.slice(1), fourth];
      const deliveryProbe=monitorTaskFairness(), sent=performance.now();
      await renderer.replaceAssets(next.map(id=>assets.get(id)),{signal,live:true});
      const slideScheduledMs=performance.now()-sent;
      visible=next;
      await renderer.prepareReview(fourth,'neutral',{stageMotion:'startle'});
      reactionStart=performance.now();
      // The animation callback was registered first and draws the slide's first frame.
      await new Promise(r=>requestAnimationFrame(r));
      if(error)throw error;
      const firstDrawMs=performance.now()-sent, delivery=deliveryProbe.stop();
      rows.push({fourth,prewarmed,prefetchWallMs,fetchMs,slowestWork,preparation:prep,slideScheduledMs,firstDrawMs,delivery});
      await new Promise(r=>setTimeout(r,550));
      if(error)throw error;
      if(renderer.inspect().transition)throw Error('slide did not finish: '+fourth);
      const retired=ids[i];
      if(!visible.includes(retired)){assets.delete(retired);delete data[retired];}
    }
    const gl=canvas.getContext('webgl'), ext=gl.getExtension('WEBGL_debug_renderer_info');
    return {candidate:index.candidate,packageSha256,renderer:ext?gl.getParameter(ext.UNMASKED_RENDERER_WEBGL):null,
      scope:'desktop review renderer, 3 visible neutral actors, prefetch fourth (including candidate bytes), startle on arrival', rows};
  } finally { cancelAnimationFrame(animation);renderer?.dispose();controller.abort();source.dispose(); }
}"""


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ["assets", "motions", "candidate", "output"]:
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--port", type=int, default=8897)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.output.exists():
        parser.error("Choose a fresh output path")
    with server_for(args.assets, args.motions, args.candidate, args.port) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        origin = f"http://127.0.0.1:{server.server_port}"
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(args=["--enable-gpu", "--use-angle=d3d11"])
                try:
                    page = browser.new_page(viewport={"width": 1000, "height": 700})
                    page.route("**/*", lambda route: route.continue_() if route.request.url.startswith((origin + "/", "data:")) else route.abort())
                    page.route(origin + "/probe", lambda route: route.fulfill(content_type="text/html",
                        body='<meta charset="utf-8"><canvas style="width:900px;height:560px"></canvas>'))
                    page.goto(origin + "/probe")
                    report = page.evaluate(PROBE)
                finally:
                    browser.close()
        finally:
            server.shutdown()
            thread.join()
    rows = report["rows"]
    report["maxima"] = {
        "prefetchWallMs": max(row["prefetchWallMs"] for row in rows),
        "prepOrdinaryMs": max(row["preparation"]["ordinaryTaskMaxWaitMs"] for row in rows),
        "prepUserBlockingMs": max(row["preparation"]["userBlockingMaxGapMs"] for row in rows),
        "deliveryOrdinaryMs": max(row["delivery"]["ordinaryTaskMaxWaitMs"] for row in rows),
        "deliveryUserBlockingMs": max(row["delivery"]["userBlockingMaxGapMs"] for row in rows),
        "slideScheduledMs": max(row["slideScheduledMs"] for row in rows),
        "firstDrawMs": max(row["firstDrawMs"] for row in rows),
    }
    metrics = report["maxima"]
    report["withinReferenceThresholds"] = (len(rows) == 22 and metrics["prefetchWallMs"] <= 300
        and max(metrics["prepOrdinaryMs"], metrics["deliveryOrdinaryMs"]) <= 100
        and max(metrics["prepUserBlockingMs"], metrics["deliveryUserBlockingMs"]) <= 50 and metrics["firstDrawMs"] <= 300)
    with args.output.open("x", encoding="utf8", newline="\n") as out:
        json.dump(report, out, indent=2, ensure_ascii=False)
        out.write("\n")
    print(json.dumps(metrics))
    return 0 if report["withinReferenceThresholds"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
