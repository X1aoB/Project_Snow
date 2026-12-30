"""Export only immutable, fingerprinted public UI bytes from a reviewed commit."""

import argparse
import base64
import json
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from mobile.personal import pack  # noqa: E402
from scripts import candidate_assets_210  # noqa: E402


def export(revision, *, candidate_210: Path | None = None):
    if not re.fullmatch("[a-f0-9]{40}", revision):
        raise ValueError("provide the full public web commit")
    if candidate_210 is not None:
        preview = candidate_assets_210.load(candidate_210, revision)
        files = {url: base64.b64encode(data).decode("ascii") for url, data in preview.files.items()}
        return {"entry": preview.entry, "files": files, "candidate": preview.provenance}
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch)
        manifest = pack.export_site(root, revision=revision)
        files = {}
        for _, url, data in pack.ui_files(root, manifest):
            files[url] = base64.b64encode(data).decode("ascii")
        entries = [url for url in files if pack.ENTRY.fullmatch(url)]
        page = (root / "public_frontend/index.html").read_text("utf8")
        if len(entries) != 1 or f'src="{entries[0]}"' not in page:
            raise ValueError("ambiguous public web entry")
        return {"entry": entries[0], "files": files}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision")
    parser.add_argument("--candidate-210", type=Path, help="verify and use a prepare_candidate_210 output")
    args = parser.parse_args()
    print(json.dumps(export(args.revision, candidate_210=args.candidate_210)))
