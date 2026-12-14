"""Build or serve the K-S3 phone measurement page with the approved product assets."""
from argparse import ArgumentParser
import hashlib
import json
from pathlib import Path
import shutil
import threading

from serve_spine_motion_review import APP, server_for


def digest(content):
    return hashlib.sha256(content).hexdigest()


def build(assets, reserve, review):
    reference = reserve / "derived/spine-expr/reference-index.json"
    if digest(reference.read_bytes()) != "4d7a56840ec3fb7bd210ab2e6cd12dd70c69d03a26d4e44b50c26ffae778b8e2":
        raise ValueError("Static portrait source changed")
    inputs = json.loads(reference.read_bytes())
    static_root = Path(inputs["reference_root"])
    index = (assets / "public/index.json").read_bytes()
    seal = digest((assets / "SHA256SUMS").read_bytes())
    if seal != "4f230e531b18b7169d385520928241b908b6ca9a1bd1dfbef6c1e5fa3422ac40":
        raise ValueError("Expected the 2.0.0 candidate's sealed public assets")
    roster = json.loads((assets / "character-map.json").read_bytes())
    sources = {item["character_id"]: item for item in inputs["entries"]}
    if len(roster) != 22 or set(json.loads(index)["characters"]) != set(sources):
        raise ValueError("Static and dynamic character sets differ")
    review.mkdir(parents=True, exist_ok=False)
    public = review / "public"
    (public / "static").mkdir(parents=True)
    config = {"sha256": seal, "index": {"path": "index.json", "bytes": len(index), "sha256": digest(index)}, "characters": []}
    for game, name, cid, display in roster:
        if name != display or game != sources[cid]["game_id"]:
            raise ValueError("Portrait identity mismatch")
        file = sources[cid]["expressions"]["neutral"]["stage"]
        raw = (static_root / file["path"]).read_bytes()
        if digest(raw) != file["sha256"]:
            raise ValueError("Portrait hash mismatch")
        path = "static/" + cid + ".webp"
        (public / path).write_bytes(raw)
        config["characters"].append({"characterId": cid, "gameId": game, "label": name,
                                    "neutral": {"path": path, "sha256": digest(raw), "bytes": len(raw)}})
    (public / "phone-config.json").write_bytes(json.dumps(config,ensure_ascii=False).encode())
    for file in (APP / "public_frontend_src/spine-stage/phone-review").iterdir():
        if file.is_file():shutil.copyfile(file,public/file.name)
    (review / "SHA256SUMS").write_text("".join(digest(f.read_bytes())+"  "+f.relative_to(public).as_posix()+"\n"
                                      for f in sorted(public.rglob("*")) if f.is_file()),encoding="utf8",newline="\n")


def smoke(server, output):
    from playwright.sync_api import sync_playwright
    origin=f"http://127.0.0.1:{server.server_port}"
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(args=["--enable-gpu","--use-angle=d3d11"])
            page=browser.new_page(viewport={"width":400,"height":800},reduced_motion="no-preference")
            page.route("**/*",lambda r:r.continue_() if r.request.url.startswith((origin+"/","data:")) else r.abort())
            page.goto(origin+"/phone-check.html?smoke=1")
            page.wait_for_selector("body[data-complete=true]",timeout=45000)
            report=json.loads(page.locator("#results").text_content())
            browser.close()
            swap=report["runs"][0]["swaps"][0]
            assert not report["realPhone"] and swap["completed"] and isinstance(swap["ordinaryTaskMaxWaitMs"],(float,int))
            assert isinstance(swap["userBlockingMaxGapMs"],(float,int)) and not report["issues"],report["issues"]
            output.parent.mkdir(parents=True,exist_ok=True)
            with output.open("x",encoding="utf8") as stream:json.dump(report,stream,ensure_ascii=False,indent=2)
    finally:server.shutdown();thread.join(timeout=5)


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("--assets",type=Path,default=APP/"runtime/spine-approved/2026.12.03.05")
    p.add_argument("--review",type=Path,default=APP/"runtime/spine-phone/2026.12.03.01")
    p.add_argument("--reserve",type=Path)
    p.add_argument("--build",action="store_true")
    p.add_argument("--check",type=Path)
    p.add_argument("--port",type=int,default=8900)
    args=p.parse_args()
    if args.build:
        if not args.reserve:p.error("--build requires --reserve")
        build(args.assets,args.reserve,args.review)
    else:
        if not (args.review/"public/phone-config.json").is_file():p.error("Build the phone review package first")
        server=server_for(args.assets,args.review,args.port)
        try:
            if args.check:smoke(server,args.check)
            else:
                print(f"http://127.0.0.1:{args.port}/phone-check.html",flush=True)
                server.serve_forever()
        finally:server.server_close()
