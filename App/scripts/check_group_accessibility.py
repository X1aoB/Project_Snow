"""Run the current group composer's keyboard test, then introduce one browser fault at a time."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import tempfile

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

from playwright.sync_api import sync_playwright

from tests.browser.site import Site, Visitor, chromium
from tests.browser.test_groups import check_group_keyboard

UPDATE = "update(next) { state = next; refresh(); }"
MUTATIONS = (
    ("selection_lost", "ui/group-composer.js", UPDATE, "update(next) { state = next; refresh(); input.setSelectionRange(0, 0); }"),
    ("refresh_loses_focus", "ui/group-composer.js", UPDATE, "update(next) { state = next; refresh(); input.blur(); }"),
    ("reverse_tab_selects_member", "ui/group-composer.js", 'if (event.key === "Tab" && event.shiftKey) return hide();', ""),
    ("low_contrast_muted_text", "ui/groups.css", ".mentions small { margin-left: auto; color: var(--ink-2);",
     ".mentions small { margin-left: auto; color: #aaaaaa;"),
)


def exercise(browser, mutation=None):
    """Only the synthetic site's response is changed. No production file or user profile is written."""
    with tempfile.TemporaryDirectory(prefix="group-keys-") as folder, Site(Path(folder)).running() as site:
        modified = []
        if mutation:
            name, path, before, after = mutation
            original = (APP / "public_frontend" / path).read_text(encoding="utf-8")
            if original.count(before) != 1:
                raise ValueError(f"Missing or ambiguous mutation target for {name}")

            def replace(route):
                modified.append(path)
                route.fulfill(body=original.replace(before, after), content_type="text/css" if path.endswith(".css") else "text/javascript")

        class TestVisitor(Visitor):
            def open(self, address="#home"):
                # Install before the first navigation, including versioned module URLs.
                if mutation:
                    self.context.route(lambda url: url.partition("?")[0] == f"{site.origin}/{path}", replace)
                return super().open(address)

        me = TestVisitor(site, browser)
        failure = None
        try:
            check_group_keyboard(me)
        except AssertionError as exc:
            if not mutation or str(exc) != mutation[0]:
                raise
            failure = "test_group_refresh_and_keyboard_mentions_keep_the_draft"
        finally:
            me.context.close()
        if me.unexpected():
            raise RuntimeError(f"Browser errors during {mutation[0] if mutation else 'baseline'}: {len(me.unexpected())}")
        if site.spent:
            raise RuntimeError("Unexpected simulated paid action")
        if mutation and not modified:
            raise RuntimeError(f"Browser never requested the mutation target for {name}")
        return failure


def main():
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    results = []
    with sync_playwright() as playwright:
        browser = chromium(playwright)
        try:
            exercise(browser)
            print("Baseline passed", flush=True)
            for mutation in MUTATIONS:
                failure = exercise(browser, mutation)
                print(mutation[0], "caught" if failure else "survived", flush=True)
                results.append({"name": mutation[0], "killed": bool(failure), "failedTests": [failure] if failure else []})
        finally:
            browser.close()
    report = {"package": "UI-3", "synthetic": True, "paidCalls": 0, "humanApproval": False, "mutations": results}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(report))
    if not all(row["killed"] for row in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
