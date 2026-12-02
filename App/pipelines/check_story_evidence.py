"""Verify position-only release sidecars against their immutable Wiki inputs."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path, PurePosixPath

FILES = ("retained_lines.v1.json", "annotations.v1.json")
KINDS = {"narration", "speech", "speaker", "option", "branch"}


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def rows_at(path: Path) -> list[dict]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if set(value) != {"schema_version", "rows"} or value["schema_version"] != 1 or not isinstance(value["rows"], list):
        raise ValueError(f"invalid story table: {path.name}")
    return value["rows"]


def source_path(root: Path, local_path: str) -> Path:
    p = PurePosixPath(local_path)
    if p.parts[:2] != ("Data", "Source") or ".." in p.parts or "\\" in local_path or ":" in local_path:
        raise ValueError(f"invalid wiki path: {local_path}")
    path = root.joinpath(*p.parts[1:]).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError(f"wiki path escapes Data: {local_path}")
    return path


def verify_retained_lines(path: Path, data_root: Path | None, pages: set[str] | None = None) -> int:
    """Match physical Wiki lines without tying a refreshed release to old chunk IDs."""
    retained = rows_at(path)
    if not retained:
        raise ValueError("empty retained wiki table")

    @lru_cache(maxsize=64)
    def lines(local_path):
        return source_path(data_root, local_path).read_text(encoding="utf-8-sig").splitlines()

    errors = []
    keys = set()
    for row in retained:
        if set(row) != {"local_path", "line", "sha256"}:
            raise ValueError("invalid retained wiki position fields")
        local_path, number = row["local_path"], row["line"]
        key = local_path, number
        if (type(number) is not int or number < 1 or key in keys
                or not re.fullmatch("[0-9a-f]{64}", row["sha256"])):
            raise ValueError(f"invalid retained wiki position: {key}")
        keys.add(key)
        source_path(data_root or Path("."), local_path)
        if pages is not None and local_path not in pages:
            errors.append(f"{local_path}:{number} missing from documents")
        if data_root is not None:
            try:
                match = digest(lines(local_path)[number - 1]) == row["sha256"]
            except (OSError, IndexError, UnicodeError):
                match = False
            if not match:
                errors.append(f"{local_path}:{number} retained line changed or missing")
    if errors:
        raise ValueError("\n".join(errors))
    return len(retained)


def verify_tables(tables_dir: Path, data_root: Path | None = None, documents_path: Path | None = None) -> dict:
    tables_dir = Path(tables_dir)
    docs = None
    if documents_path:
        docs = {}
        with Path(documents_path).open(encoding="utf-8") as source:
            for line in source:
                row = json.loads(line)
                docs[row["document_id"]] = row
    all_pages = {d["local_path"] for d in docs.values()} if docs is not None else None
    retained_count = verify_retained_lines(tables_dir / FILES[0], data_root, all_pages)
    annotations = rows_at(tables_dir / FILES[1])
    if not annotations:
        raise ValueError("empty story annotation table")

    @lru_cache(maxsize=64)
    def lines(local_path):
        return source_path(Path(data_root), local_path).read_text(encoding="utf-8-sig").splitlines()

    keys = set()
    spans = {}
    for row in annotations:
        allowed = {"local_path", "line", "end_line", "kind", "locations"}
        kind = row["kind"]
        if kind in {"speech", "speaker"}:
            allowed.add("speaker")
            if not re.fullmatch(r"[\w（）·？]{1,32}", row["speaker"]):
                raise ValueError("invalid speaker label")
        elif kind in {"option", "branch"}:
            allowed.update(("group", "choice"))
            if not re.fullmatch("G[0-9]{3}",row["group"]) or type(row["choice"]) is not int or row["choice"] < 1:
                raise ValueError("invalid option label")
        if set(row) != allowed or kind not in KINDS or not row["locations"]:
            raise ValueError("invalid story annotation")
        key = row["local_path"], row["line"], kind
        if type(row["line"]) is not int or type(row["end_line"]) is not int or not 0 < row["line"] <= row["end_line"] or key in keys:
            raise ValueError(f"invalid annotation line: {key}")
        keys.add(key)
        source_path(Path(data_root or "."), row["local_path"])
        if data_root and row["end_line"] > len(lines(key[0])):
            raise ValueError(f"unresolved annotation line: {key}")
        for loc in row["locations"]:
            if set(loc) != {"document_id","start","body_start","end","document_sha256"}:
                raise ValueError("invalid projection fields")
            doc_id = loc["document_id"]
            offsets = tuple(loc[k] for k in ("start","body_start","end"))
            if not re.fullmatch("doc_[a-f0-9]{16}",doc_id) or not re.fullmatch("[a-f0-9]{64}",loc["document_sha256"]):
                raise ValueError("invalid projection digest or ID")
            if not all(type(x) is int for x in offsets) or not 0 <= offsets[0] <= offsets[1] < offsets[2]:
                raise ValueError(f"invalid annotation offsets: {key}")
            spans.setdefault(doc_id, []).append((offsets[0],offsets[2],kind))
            if docs is not None:
                d = docs.get(doc_id)
                if (not d or d["local_path"] != key[0] or digest(d["text"]) != loc["document_sha256"]
                        or len(d["text"]) < offsets[2]):
                    raise ValueError(f"document projection changed: {doc_id}")
    for doc_id, ranges in spans.items():
        ordered = sorted(ranges)
        if any(cur[0] < prev[1] for prev, cur in zip(ordered, ordered[1:])):
            raise ValueError(f"overlapping story annotations: {doc_id}")
    if data_root and docs is not None:
        from collections import defaultdict
        from pipelines.build_story_annotations import project_rows
        pages = defaultdict(list)
        wanted = {r["local_path"] for r in annotations}
        for doc in docs.values():
            if doc["local_path"] in wanted:
                pages[doc["local_path"]].append(doc)
        markers = [(r, {k: r[k] for k in ("kind","speaker","group","choice") if k in r}) for r in annotations]
        rebuilt = project_rows(markers, Path(data_root), pages)
        sort_key = lambda r: (r["local_path"],r["line"],r["kind"])
        if sorted(rebuilt,key=sort_key) != sorted(annotations,key=sort_key):
            raise ValueError("annotation ranges disagree with physical wiki pages")
    return {"retained":retained_count,"annotations":len(annotations),"documents":len(spans)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tables", type=Path, required=True)
    parser.add_argument("--data", type=Path)
    parser.add_argument("--documents", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify_tables(args.tables,args.data,args.documents)))


if __name__ == "__main__":
    main()
