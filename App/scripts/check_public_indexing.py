"""Read-only indexing checks for the public gateway, separate from promotion.

Only the two canonical documents can lose noindex. Use --live-public to inspect
the real site explicitly. Never follow redirects, replay cookies, read account
endpoints or include arbitrary server strings in the report.
"""
from __future__ import annotations

import argparse
import json
import re
from contextlib import closing
from datetime import UTC, datetime
from email.message import Message
from html.parser import HTMLParser
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from xml.etree import ElementTree

HOST = "snow.xiaob.dev"
ORIGIN = f"https://{HOST}"
DOCUMENTS = ("/", "/privacy/")
RESOURCES = ("/public/v1/config", "/public/v1/characters", "/public/v1/attributions")
TARGETS = (
    *((verb, path) for path in DOCUMENTS + ("/privacy",) for verb in ("GET", "HEAD")),
    *(("GET", path) for path in ("/robots.txt", "/sitemap.xml", "/official/") + RESOURCES),
)
LIMIT = 2 * 1024 * 1024


class Declarations(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.canonical: list[str] = []
        self.robots: set[str] = set()

    def handle_starttag(self, tag, attrs):
        fields = {k: v or "" for k, v in attrs}
        if tag == "link" and "canonical" in fields.get("rel", "").lower().split():
            self.canonical.append(fields.get("href", ""))
        if tag == "meta" and fields.get("name", "").lower() in ("robots", "googlebot"):
            self.robots.update(re.findall(r"[a-z-]+", fields.get("content", "").lower()))


def sitemap_ok(body: bytes) -> bool:
    # Only a tiny standard urlset is expected. No DTDs, external entities or archives.
    if len(body) > 65536 or b"<!" in body or b"\0" in body:
        return False
    try:
        root = ElementTree.fromstring(body.decode("utf-8-sig"))
    except (ElementTree.ParseError, UnicodeError, ValueError):
        return False
    ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
    return (root.tag == ns + "urlset" and len(root) == len(DOCUMENTS)
            and sorted(node.text or "" for node in root.findall(f"{ns}url/{ns}loc")) ==
            sorted(ORIGIN + path for path in DOCUMENTS)
            and all(len(url.findall(ns + "loc")) == 1 for url in root))


def robots_ok(body: bytes) -> bool:
    # Cloudflare can prepend managed rules. Check the union of both '*' groups
    # and reject a conflicting Googlebot override rather than inferring its scope.
    rules = set()
    group = set()
    entries = False
    for raw in body.decode("utf-8-sig").splitlines():
        name, _, value = raw.partition("#")[0].partition(":")
        name, value = name.strip().lower(), value.strip()
        if name == "user-agent":
            if entries:
                group.clear()
                entries = False
            group.add(value.lower())
        if name in {"allow", "disallow"}:
            entries = True
            if "googlebot" in group:
                return False
            if "*" in group:
                rules.add((name, value))
        if name == "sitemap":
            rules.add((name, value))
    expected = {
        ("allow", "/"), ("sitemap", ORIGIN + "/sitemap.xml"),
        *(("allow", path + "$") for path in RESOURCES),
        *(("disallow", path) for path in ("/public/v1/", "/public/v2/", "/api/", "/workspace/")),
    }
    return rules == expected


def inspect(method: str, path: str, status: int, headers: Message, body: bytes) -> dict:
    tags = headers.get_all("X-Robots-Tag", [])
    tokens = {word for tag in tags for word in re.split(r"[\s,]+", tag.lower())}
    noindex = bool({"noindex", "none"} & tokens)
    global_block = any(re.search(r"(?:^|,)\s*(?:noindex|none)\s*(?:,|$)", tag, re.I)
                       for tag in tags if ":" not in tag)
    kind = headers.get_content_type()
    errors = []
    row = {"method": method, "path": path, "status": status, "header_count": len(tags),
           "noindex": noindex, "failures": errors}
    if status != (308 if path == "/privacy" else 200):
        errors.append("status")
    if path in DOCUMENTS:
        if tags:
            errors.append("unexpected_x_robots_tag")
        if kind != "text/html":
            errors.append("expected_html")
        if "no-store" not in headers.get("Cache-Control", "").lower().replace(" ", "").split(","):
            errors.append("cache_policy")
        if method == "GET":
            parser = Declarations()
            parser.feed(body.decode("utf-8-sig"))
            parser.close()
            row["canonical_matches"] = parser.canonical == [ORIGIN + path]
            row["meta_index_follow"] = {"index", "follow"} <= parser.robots and not (
                parser.robots & {"none", "noindex", "nofollow"}
            )
            if not row["canonical_matches"]:
                errors.append("canonical")
            if not row["meta_index_follow"]:
                errors.append("meta")
    else:
        if not global_block:
            errors.append("missing_noindex")
        if path == "/privacy" and headers.get_all("Location", []) != ["/privacy/"]:
            errors.append("privacy_redirect")
        if path == "/robots.txt" and (kind != "text/plain" or not robots_ok(body)):
            errors.append("robots")
        if path == "/sitemap.xml" and (kind not in {"text/xml", "application/xml"} or not sitemap_ok(body)):
            errors.append("sitemap")
        if path in RESOURCES and kind != "application/json":
            errors.append("expected_json")
    return row


def read(method: str, path: str, port: int | None) -> dict:
    if (method, path) not in TARGETS:
        raise ValueError("Unreviewed target")
    connection = (HTTPSConnection(HOST, timeout=12) if port is None else
                  HTTPConnection("127.0.0.1", port, timeout=12))
    with closing(connection):
        connection.request(method, path, headers={"Host": HOST, "User-Agent": "ProjectSnow-IndexCheck/1"})
        with connection.getresponse() as response:
            body = response.read(LIMIT + 1) if path in DOCUMENTS + ("/sitemap.xml", "/robots.txt") else b""
            if len(body) > LIMIT:
                raise ValueError("Unexpected response size")
            return inspect(method, path, response.status, response.headers, body)


def check(port: int | None) -> dict:
    rows = []
    for method, path in TARGETS:
        stamp = datetime.now(UTC).isoformat(timespec="seconds")
        try:
            row = read(method, path, port)
        except (HTTPException, OSError, ValueError, UnicodeError):
            row = {"method": method, "path": path, "failures": ["response_unverified"]}
        rows.append({"utc": stamp, **row})
    return {"scope": "live-public" if port is None else "loopback-public",
            "http_pass": not any(r["failures"] for r in rows), "checks": rows}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--live-public", action="store_true", help="Read snow.xiaob.dev via verified HTTPS")
    choice.add_argument("--loopback-port", type=int, help="Read a local test gateway by port")
    args = parser.parse_args()
    if args.loopback_port is not None and not 1 <= args.loopback_port <= 65535:
        parser.error("Invalid loopback port")
    result = check(args.loopback_port)
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 0 if result["http_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
