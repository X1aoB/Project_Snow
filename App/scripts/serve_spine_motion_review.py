"""Loopback-only A/B view of the original and proposed stage motions."""
from argparse import ArgumentParser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import threading
from urllib.parse import unquote, urlsplit

APP = Path(__file__).resolve().parents[1]


def server_for(assets, motions, port):
    if port != 8863 and not 8870 <= port <= 65535:
        raise ValueError("Use port 8863 or 8870+")
    routes = {"/modules/":APP/"public_frontend/modules","/spine-stage/":assets.resolve()/"public","/":motions.resolve()/"public"}
    mimetypes.add_type("text/javascript",".mjs")
    class Handler(SimpleHTTPRequestHandler):
        def log_message(self,*args):pass
        def list_directory(self,path):
            self.send_error(404)
        def translate_path(self, url):
            path=unquote(urlsplit(url).path)
            for prefix,root in routes.items():
                if path.startswith(prefix):
                    relative=path[len(prefix):] or "index.html"
                    file=(root/relative).resolve()
                    if file.is_relative_to(root.resolve()) and file.is_file():return str(file)
                    break
            return str(routes["/"]/"missing")
        def end_headers(self):
            self.send_header("Cache-Control","no-cache")
            self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self'; style-src-attr 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; object-src 'none'")
            super().end_headers()
    class LocalServer(ThreadingHTTPServer):
        def handle_error(self,request,client_address):
            import sys
            error=sys.exc_info()[1]
            if not isinstance(error,ConnectionError):raise error
    return LocalServer(("127.0.0.1",port), Handler)


def check(server, output):
    from playwright.sync_api import sync_playwright
    output.mkdir(parents=True,exist_ok=False)
    origin=f"http://127.0.0.1:{server.server_port}"
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    rows=[]
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(args=["--enable-gpu","--use-angle=d3d11"])
            context=browser.new_context(viewport={"width":940,"height":760})
            context.route("**/*",lambda route:route.continue_() if route.request.url.startswith((origin+"/","data:")) else route.abort())
            page=context.new_page()
            page.on("pageerror",lambda error:print("Page error", error,flush=True))
            page.goto(origin)
            page.get_by_text("两侧共用同一播放时间。",exact=True).wait_for()
            roster=page.locator("#actor option").evaluate_all("(options)=>options.map(o=>o.value)")
            for character in roster:
                page.select_option("#actor",character)
                page.get_by_text("两侧共用同一播放时间。",exact=True).wait_for()
                for motion in ["lean_in","tremble","recoil","startle"]:
                    page.select_option("#motion",motion)
                    frames=page.evaluate("""()=>[0,.2,1].map(time=>{
                      const control=document.querySelector('#seek');control.value=time;control.dispatchEvent(new Event('input'));
                      const bytes=[...document.querySelectorAll('canvas')].map(c=>{
                        const gl=c.getContext('webgl'),a=new Uint8Array(c.width*c.height*4);
                        gl.readPixels(0,0,c.width,c.height,gl.RGBA,gl.UNSIGNED_BYTE,a);return a;
                      });
                      let changed=0,visible=0;for(let i=0;i<bytes[0].length;i+=4){
                        if(bytes[0][i+3])visible++;
                        if(bytes[0][i]!==bytes[1][i]||bytes[0][i+1]!==bytes[1][i+1]||bytes[0][i+2]!==bytes[1][i+2]||bytes[0][i+3]!==bytes[1][i+3])changed++;
                      }return {time,changed,visible};
                    })""")
                    rows.append(dict(characterId=character,motion=motion,frames=frames))
                page.locator("#seek").evaluate("e=>{e.value=.2;e.dispatchEvent(new Event('input'));}")
                page.locator("section").screenshot(path=str(output/f"{character}.png"))
                (output/"frames.json").write_text(json.dumps(rows,indent=2),encoding="utf8")
            browser.close()
    finally:server.shutdown()
    if len(rows)!=88 or any(row["frames"][0]["changed"] or row["frames"][2]["changed"]
                            or not row["frames"][1]["changed"] or any(f["visible"]<100 for f in row["frames"]) for row in rows):
        raise RuntimeError("Inspect frames.json for a neutral mismatch, missing motion or transparent frame")


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("--assets",type=Path,default=APP/"runtime/spine-approved/2026.12.03.05")
    p.add_argument("--motions",type=Path,default=APP/"runtime/spine-motion/2026.12.03.01")
    p.add_argument("--port",type=int,default=8899)
    p.add_argument("--check",type=Path)
    args=p.parse_args()
    server=server_for(args.assets,args.motions,args.port)
    try:
        if args.check:check(server,args.check)
        else:
            print(f"小吉终端 · 舞台动作对照 http://127.0.0.1:{args.port}",flush=True)
            server.serve_forever()
    finally:server.server_close()
