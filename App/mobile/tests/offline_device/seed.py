"""Prepare a disposable, synthetic profile for the offline, test-only WebView.

Nothing from this tool is included in a personal APK. The fixture only knows
the test site's fake identities. Do not export a browser profile or cookies.
"""

import argparse
import hashlib
import importlib.util
import io
import json
import logging
import os
import subprocess
import sys
import tarfile
import tempfile
import traceback
from pathlib import Path

APP = Path(__file__).resolve().parents[3]


def export(root, revision):
    data = subprocess.run(
        [
            "git",
            "-c",
            "core.autocrlf=false",
            "archive",
            revision + ":App",
            "public_frontend",
            "frontend/shared",
            "frontend/assets/immersive",
            "backend",
            "tests/browser/test_phone_letter_worker.py",
            "config",
            "migrations",
        ],
        cwd=APP.parent,
        capture_output=True,
        check=True,
        timeout=60,
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as package:
        for member in package:
            if member.isdir():
                continue
            target = root / member.name
            if not member.isfile() or not target.resolve().is_relative_to(root):
                raise ValueError("invalid fixture")
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_bytes(package.extractfile(member).read())


PROFILE = """
async () => {
  const data = { items:{...localStorage}, databases:[] };
  for (const {name,version} of await indexedDB.databases()) {
    const db = await new Promise((ok,no) => {
      const r=indexedDB.open(name);
      r.onsuccess=()=>ok(r.result); r.onerror=no;
    });
    const stores = [];
    for(const table of db.objectStoreNames){
      const tx = db.transaction(table), s = tx.objectStore(table);
      const rows = s.getAll(), keys = s.getAllKeys();
      const indexes = Array.from(s.indexNames,key => {
        const i = s.index(key);
        return {key,keyPath:i.keyPath,unique:i.unique,multiEntry:i.multiEntry};
      });
      await new Promise((ok,no)=>{tx.oncomplete=ok;tx.onabort=no;});
      stores.push({name:table,keyPath:s.keyPath,autoIncrement:s.autoIncrement,indexes,
        rows:rows.result,keys:keys.result});
    }
    db.close();
    data.databases.push({name,version,stores});
  }
  for (const path of ['/public/v1/config','/public/v1/characters','/public/v2/account']) {
    const response=await fetch(path,{cache:'no-store'});
    if (!response.ok) throw Error('missing fixture');
    data[path]=await response.json();
  }
  return data;
}
"""


def build(args):
    logging.disable(logging.CRITICAL)
    dest = args.output.resolve()
    dest.mkdir(exist_ok=False)
    for name in list(os.environ):
        if name.startswith(("PUBLIC_", "PROJECT_SNOW_", "QDRANT_", "SMTP_", "EMBEDDING_", "NEO4J_")):
            del os.environ[name]
    sys.path.insert(0, str(APP))
    from playwright.sync_api import sync_playwright

    from mobile.tests.preview import offline

    with tempfile.TemporaryDirectory(dir=dest, ignore_cleanup_errors=True) as td:
        root = Path(td)
        export(root, args.revision)
        sys.path.insert(0, str(root))
        os.chdir(APP)
        with sync_playwright() as play:
            sys.addaudithook(offline)
            from tests.browser.site import Site, Visitor
            from tests.browser.test_phone_lifecycle import APP as origin

            spec = importlib.util.spec_from_file_location(
                "worker_check", root / "tests/browser/test_phone_letter_worker.py"
            )
            helper = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(helper)
            prepared, asleep = helper.prepared, helper.asleep

            browser = play.chromium.launch(
                executable_path=args.browser,
                args=[
                    "--disable-background-networking",
                    "--disable-sync",
                    "--disable-component-update",
                    "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
                    "--disable-default-apps",
                ],
            )
            try:
                runtime = root / "temp-site"
                runtime.mkdir()
                site = Site(runtime)
                site.serve(root)
                with site.running():

                    def visitor(**options):
                        person = Visitor(site, browser, service_workers="block", **options)
                        person.expected = []
                        return person

                    me, plan = prepared(visitor)
                    data = me.page.evaluate(PROFILE)
                    assert data["/public/v2/account"]["signed_in"]
                    assert not site.count("letter")
                    asleep(me, "pause")
                    with me.page.expect_response(origin + "/public/v2/letters") as reply:
                        assert me.run("return lettersProbe.ask(value)", plan)
                        result = me.until("return lettersProbe.results.at(-1)")
                    assert site.count("letter") == 1 and result["status"] == "delivered"
                    body = reply.value.json()
                    assert body["request_id"] == plan["planId"]
                    for key in ("model", "usage", "provider", "credential"):
                        body.pop(key, None)
                    data["reply"] = body
                    me.page.unroute_all(behavior="wait")
                    me.context.close()
                    if args.hosted:
                        # A fresh synthetic account with an account-managed line.
                        # No hosted permit is granted by the fixture initializer.
                        person = helper.app(visitor, bridge=helper.BRIDGE, letters=True)
                        person.scene_settled()
                        helper.fill_in(person, "managedprobe2", new=True, sync=False)
                        person.until("""return host.state.account?.signed_in && !host.state.changingAccount &&
                            !host.state.staleProactiveWorld && !host.state.account.records.enabled""")
                        person.scene_settled()
                        person.run(
                            "await host.saveUiPreferences({viewPreferences:{quietHours:{enabled:false}}},1)"
                        )
                        person.run("void host.openConnect()")
                        dialog = person.page.locator("dialog.connect[open]")
                        assert dialog.get_by_label("加密存到我的账号").is_checked()
                        dialog.get_by_label("API Key", exact=True).fill(helper.KEY)
                        dialog.get_by_role("button", name="接通", exact=True).click()
                        dialog.wait_for(state="detached")
                        person.until("""return host.configured() && host.state.credentialRetention==="tab" &&
                            host.state.account.line?.credential === host.state.credential &&
                            host.state.featurePreferences?.proactivePreferences?.enabled""")
                        data = person.page.evaluate(PROFILE)
                        assert data["/public/v2/account"]["line"]
                        feature = data["/public/v1/config"]["proactive_messages"]["letters"]
                        feature["hosted"] = {
                            "enabled": True,
                            "notice_version": "phone-letter-cost-1",
                            "duration": "2h",
                        }
                        data.update(reply=body, hosted=True)
                        person.page.unroute_all(behavior="wait")
                        person.context.close()
            finally:
                browser.close()
        serialized = json.dumps(data, separators=(",", ":")).encode()
        print("Synthetic local fixture only", len(data["databases"]), len(serialized), flush=True)
        print(
            "Schema",
            [
                (store["name"], len(store["rows"]))
                for db in data["databases"]
                for store in db["stores"]
                if store["rows"]
            ],
            flush=True,
        )
        (dest / "synthetic.json").write_bytes(serialized)
        (dest / "source.txt").write_text(
            args.revision + "\n" + hashlib.sha256(serialized).hexdigest() + "\n", "utf-8"
        )


if __name__ == "__main__":
    # Suppress third-party teardown traces, which can include fixture headers.
    sys.stderr = open(os.devnull, "w")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision")
    parser.add_argument("browser")
    parser.add_argument("output", type=Path)
    parser.add_argument("--hosted", action="store_true")
    try:
        build(parser.parse_args())
    except Exception as problem:
        import re

        print(re.findall(r"ERR_[A-Z_]+", str(problem)))
        print(
            type(problem).__name__,
            [(Path(f.filename).name, f.lineno) for f in traceback.extract_tb(problem.__traceback__)[-12:]],
        )
        sys.exit(1)
