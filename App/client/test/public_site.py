"""Exercise the exact fingerprinted entry and packaged resources against disposable fixtures."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

CLIENT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CLIENT.parent))

from mobile.personal import pack  # noqa: E402
from tests.browser.site import Site  # noqa: E402


def main():
    index = json.loads((CLIENT / "generated/index.json").read_bytes())
    electron = subprocess.check_output(["node", "-p", "require('electron')"], cwd=CLIENT, text=True).strip()
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        web = root / "web"
        pack.export_site(web, revision=index["source"])
        if f'src="{index["entry"]}"' not in (web / "public_frontend/index.html").read_text("utf8"):
            raise RuntimeError("Pack and document entries differ")
        server = Site(root)
        server.serve(web)
        with server.running():
            result = subprocess.run(
                [electron, "test/public-site.cjs", server.origin],
                cwd=CLIENT,
                capture_output=True,
                timeout=70,
                env={**os.environ, "TEMP": temp, "TMP": temp, "TMPDIR": temp},
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        if server.spent:
            raise RuntimeError("Unexpected model attempt in the fixture")
        if result.returncode:
            raise RuntimeError("Electron public fixture failed at step " + str(result.returncode))
        receipt = json.loads(result.stdout)
        if not receipt["login"] or not receipt["line"] or not receipt["entry"] or receipt["hits"] < 10:
            raise RuntimeError("Incomplete desktop fixture")
        print(json.dumps({"source": index["source"], **receipt}))


if __name__ == "__main__":
    main()
