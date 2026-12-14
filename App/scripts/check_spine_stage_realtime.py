"""Read-only local preview with native browser RAF; never downloads a browser."""
import argparse
import json
import mimetypes
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import threading
import time
from urllib.parse import unquote, urlsplit

from serve_spine_stage_preview import checked_package

APP=Path(__file__).resolve().parents[1]
SOURCE=APP/'public_frontend_src/spine-stage'


def main():
    parser=argparse.ArgumentParser();parser.add_argument('package',type=Path);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--serve-only',action='store_true');parser.add_argument('--port',type=int,default=8798)
    args=parser.parse_args();package=checked_package(args.package)
    csp=re.search(r'Content-Security-Policy "([^"]+)"',(APP/'infra/Caddyfile').read_text()).group(1)
    mimetypes.add_type('text/javascript','.mjs')
    class Handler(SimpleHTTPRequestHandler):
        def log_message(self,*_):pass
        def do_POST(self):
            origin=f'http://127.0.0.1:{self.server.server_port}'
            length=int(self.headers.get('Content-Length','0'))
            if self.path!='/results' or self.headers.get('Origin')!=origin or not 0<length<=100000:
                self.send_error(400);return
            value=json.loads(self.rfile.read(length))
            if not isinstance(value,dict) or not isinstance(value.get('rows'),list):self.send_error(400);return
            args.output.parent.mkdir(parents=True,exist_ok=True)
            target=args.output.parent/f'native-raf-{time.time_ns()}.json'
            target.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\n')
            self.send_response(204);self.end_headers()
        def do_GET(self):
            path=unquote(urlsplit(self.path).path)
            if '..' in path.split('/') or '\\' in path:
                self.send_error(400);return
            if path=='/':
                value=b'<!doctype html><meta charset="utf-8"><title>Native RAF roster regression</title><div id="host" style="width:960px;height:620px"></div><pre id="results">running</pre><script type="module" src="/roster-realtime.mjs"></script>'
                self.send_response(200);self.send_header('Content-Type','text/html');self.end_headers();self.wfile.write(value);return
            target=package/path.lstrip('/')
            if path=='/roster-realtime.mjs':target=SOURCE/'preview/roster-realtime.mjs'
            elif path.startswith('/modules/'):
                candidate=APP/'public_frontend/modules/character-stage'/path.removeprefix('/modules/')
                if candidate.is_file():target=candidate
            if not target.resolve().is_relative_to(APP) or not target.is_file():self.send_error(404);return
            self.send_response(200);self.send_header('Content-Type',mimetypes.guess_type(target)[0] or 'application/octet-stream');self.end_headers();self.wfile.write(target.read_bytes())
        def end_headers(self):
            self.send_header('Content-Security-Policy',csp);self.send_header('Cache-Control','no-store');super().end_headers()
    server=ThreadingHTTPServer(('127.0.0.1',args.port if args.serve_only else 0),Handler);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    reports=[]
    try:
        if args.serve_only:
            print(f'http://127.0.0.1:{server.server_port}/?block=236',flush=True)
            thread.join();return
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser=p.chromium.launch()
            try:
                for block in (0,236,650):
                    page=browser.new_page(viewport={'width':1100,'height':900},device_scale_factor=2);errors=[]
                    page.on('pageerror',lambda e:errors.append(str(e)))
                    page.goto(f'http://127.0.0.1:{server.server_port}/?block={block}')
                    page.wait_for_selector('body[data-complete="true"]',timeout=30000)
                    report=json.loads(page.locator('#results').inner_text());report['pageErrors']=errors
                    reports.append(report);page.close()
                    print(json.dumps({k:report.get(k) for k in ('passed','blockMs','loadWallMs','first','last')}))
            finally:browser.close()
    finally:server.shutdown();server.server_close();thread.join()
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(reports,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\n')
    if not all(r['passed'] and not r['pageErrors'] and not r['violations'] for r in reports):raise SystemExit(1)


if __name__=='__main__':main()
