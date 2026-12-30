"""Run the exact request_body directives at each hop on disposable loopback ports."""
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
from socket import socket
import threading
from types import SimpleNamespace

from infra.private_preview import INFRA
from tests.test_private_preview import local_caddy


def test_edge_and_app_proxy_keep_the_same_bounded_upload_budget(tmp_path):
    accepted = []

    class Sink(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            size = int(self.headers["Content-Length"])
            if len(self.rfile.read(size)) == size:
                accepted.append((self.path, size))
                self.send_response(204)
                self.end_headers()

    with ThreadingHTTPServer(("127.0.0.1", 0), Sink) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with socket() as inner, socket() as outer:
                for item in (inner, outer):
                    item.bind(("127.0.0.1", 0))
                ports = [x.getsockname()[1] for x in (inner, outer)]
            config = tmp_path / "Caddyfile"
            directives = ["{\n admin off\n persist_config off\n auto_https off\n}"]
            upstream = server.server_port
            for path, port in zip(("Caddyfile", "OriginEdge.Caddyfile"), ports):
                content = (INFRA / path).read_text(encoding="utf-8")
                limits = re.search(r"@(?:group|large)_calls path .*?max_size 65536\s*}", content, re.S).group()
                directives.append(f"http://:{port} {{\nbind 127.0.0.1\n{limits}\nreverse_proxy 127.0.0.1:{upstream}\n}}")
                upstream = port
            config.write_text("\n".join(directives))
            with local_caddy(SimpleNamespace(config=config, origin=f"http://127.0.0.1:{upstream}")):
                def post(path, size):
                    connection = HTTPConnection("127.0.0.1", upstream, timeout=5)
                    try:
                        connection.request("POST", path, b" " * size)
                        return connection.getresponse().status
                    finally:
                        connection.close()
                push = "/public/v2/records/push"
                assert post(push, 1000000) == 204
                assert post("/public/v2/records/clear", 65537) >= 400
                assert post(push, 2097153) >= 400
                image = "/public/v2/chat/image/stream"
                assert post(image, 14680064) == 204
                assert post(image, 14680065) >= 400
                assert post("/public/v2/chat/image/check", 65537) >= 400
                assert accepted == [(push, 1000000), (image, 14680064)]
        finally:
            server.shutdown()
            worker.join(timeout=3)
