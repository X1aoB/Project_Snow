"""Play every reaction through the product stage in a real browser, on the sealed package.

Synthetic lines only. Checks that each live line uses the bone cue, that the stage never falls back,
and how long other work waits while the cues load and play.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import re
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from playwright.sync_api import sync_playwright

APP = Path(__file__).resolve().parents[1]
HTML = b'<!doctype html><meta charset=utf-8><body style="margin:0;background:#dfe9f3"><div id="stage" style="position:relative;width:900px;height:700px"></div>'
PROBE = """async ({ids,root,lines,hold,bones})=>{
  const [{createCharacterStage},{approvedStageOptions},{monitorTaskFairness}]=await Promise.all([
    import('/modules/character-stage/character-stage.mjs'),import('/modules/character-stage/product.mjs'),import('/modules/character-stage/task-fairness.mjs')]);
  const host=document.querySelector('#stage'),a=approvedStageOptions({root}),scope={sceneKey:'check',epoch:1},statuses=[];
  let renderer=null;
  const stage=createCharacterStage({...a.options,host,mode:ids.length>1?'gathering':'single',characterIds:ids,channel:'in_person',
    dynamicEnabled:true,onStatus:v=>statuses.push(v),mountStatic:()=>({update(){},dispose(){}}),
    async createDynamic(args){return renderer=await a.options.createDynamic(args);}});
  const until=async(ok,what)=>{const start=performance.now();while(!ok()){if(performance.now()-start>20000)throw Error(what+' '+JSON.stringify(statuses.at(-1)));await new Promise(r=>setTimeout(r,10));}};
  const load=monitorTaskFairness();
  stage.setParticipants({...scope,characterIds:ids});
  await until(()=>statuses.some(s=>s.renderer==='dynamic'),'stage');const shown=performance.now();
  if(bones)await until(()=>renderer.inspect().animation.every(x=>x.reactionReady),'reactions');
  await new Promise(r=>setTimeout(r,150));
  const result={readyAfterMs:Math.round(performance.now()-shown-150),loading:load.stop(),lines:[]};
  const play=monitorTaskFairness();let n=0;
  for(const [id,expressionState,stageMotion] of lines){
    await stage.presentUtterance({...scope,requestId:'r'+(++n),utteranceIndex:0,characterId:id,expressionState,stageMotion,live:true});
    // inspect() queries the driver, so look once near the peak and leave the rest of the line alone.
    await new Promise(r=>setTimeout(r,180));
    const row=renderer.inspect().animation.find(x=>x.characterId===id);
    if(!row)throw Error('stage fell back: '+JSON.stringify(statuses)+[id,expressionState,stageMotion]);
    if(row.reactionBones!==bones)throw Error('wrong cue: '+[id,expressionState,stageMotion,row.reactionBones].join('/'));
    await new Promise(r=>setTimeout(r,620));
    if(statuses.at(-1).renderer!=='dynamic')throw Error('fallback '+JSON.stringify(statuses.at(-1)));
    result.lines.push([id,expressionState,stageMotion]);
  }
  result.playing=play.stop();
  if(hold){const [id,expressionState,stageMotion]=hold;
    await stage.presentUtterance({...scope,requestId:'hold-0',utteranceIndex:0,characterId:id,expressionState,stageMotion:'none',live:true});
    await until(()=>renderer.inspect().animation.find(x=>x.characterId===id).expression===expressionState,'expression');await new Promise(r=>setTimeout(r,900));
    await stage.presentUtterance({...scope,requestId:'hold-1',utteranceIndex:0,characterId:id,expressionState,stageMotion,live:true});
    await until(()=>renderer.inspect().animation.find(x=>x.characterId===id).motionTime>.2,'peak');stage.pause=()=>{};window.checkHold=true;}
  else{stage.dispose();a.source.dispose();}
  return result;
}"""


def serve(public: Path, port: int) -> ThreadingHTTPServer:
    csp = re.search(r'Content-Security-Policy "([^"]+)"', (APP / "infra/Caddyfile").read_text(encoding="utf-8")).group(1)
    mimetypes.add_type("text/javascript", ".mjs")
    roots = {"/spine-stage/": public, "/modules/": (APP / "public_frontend/modules").resolve()}

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def end_headers(self):
            self.send_header("Content-Security-Policy", csp.replace("style-src 'self'", "style-src 'self' 'unsafe-inline'"))
            super().end_headers()

        def do_GET(self):
            if self.path != "/":
                return super().do_GET()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(HTML)

        def translate_path(self, raw):
            path = unquote(urlsplit(raw).path)
            for prefix, base in roots.items():
                target = (base / path[len(prefix):]).resolve()
                if path.startswith(prefix) and target.is_relative_to(base) and target.is_file():
                    return str(target)
            return str(public / "missing")

    class Server(ThreadingHTTPServer):
        daemon_threads = True

        def handle_error(self, request, client_address):
            pass  # an abandoned page closes its downloads

    server = Server(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--port", type=int, default=8892)
    parser.add_argument("--limit", type=int, default=22)
    parser.add_argument("--baseline", action="store_true", help="Play the same lines on a package without reactions")
    args = parser.parse_args()
    public = (args.package / "public").resolve()
    index = json.loads((public / "index.json").read_bytes())
    motions = ["lean_in", "tremble", "recoil", "startle"]
    first = json.loads((public / next(iter(index["characters"].values()))["path"]).read_bytes())
    states = ["neutral", *first["states"]]
    ids = list(index["characters"])
    args.output.mkdir(parents=True)
    server, rows = serve(public, args.port), []
    origin = f"http://127.0.0.1:{args.port}"
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome", args=["--enable-gpu", "--use-angle=d3d11"])
            for n, cid in enumerate(ids[:args.limit]):
                # Walk through every expression, interrupting each gesture, then repeat one while it plays.
                order = states[n % len(states):] + states[:n % len(states)]
                lines = [(cid, state, motions[(n + i) % 4]) for i, state in enumerate(order)]
                lines += [(cid, "focused", motions[i]) for i in range(4)]
                page = browser.new_page(viewport={"width": 900, "height": 700})
                page.goto(origin)
                rows.append({"characterId": cid, **page.evaluate(PROBE, {"ids": [cid], "root": origin + "/spine-stage/", "lines": lines, "hold": None, "bones": not args.baseline})})
                page.close()
            for n in range(0, min(args.limit, len(ids)) - 2, 3):
                trio = ids[n:n + 3]
                lines = [(trio[i % 3], states[(n + i) % len(states)], motions[i % 4]) for i in range(6)]
                page = browser.new_page(viewport={"width": 900, "height": 700})
                page.goto(origin)
                rows.append({"gathering": trio, **page.evaluate(PROBE, {"ids": trio, "root": origin + "/spine-stage/", "lines": lines, "hold": None, "bones": not args.baseline})})
                page.close()
            for cid, state, motion in ((ids[0], "happy", "startle"), (ids[3], "neutral", "recoil")):
                page = browser.new_page(viewport={"width": 900, "height": 700})
                page.goto(origin)
                page.evaluate(PROBE, {"ids": [cid], "root": origin + "/spine-stage/", "lines": [], "hold": [cid, state, motion], "bones": not args.baseline})
                page.screenshot(path=str(args.output / f"{cid}-{state}-{motion}.png"))
                page.close()
            browser.close()
    finally:
        server.shutdown()
    worst = {phase: {key: round(max(row[phase][key] for row in rows), 1) for key in ("ordinaryTaskMaxWaitMs", "userBlockingMaxGapMs")}
             for phase in ("loading", "playing")}
    summary = {"stages": len(rows), "lines": sum(len(row["lines"]) for row in rows), "worst": worst,
               "reactionsReadyAfterMs": max(row["readyAfterMs"] for row in rows)}
    (args.output / "report.json").write_text(json.dumps({"summary": summary, "rows": rows}, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
