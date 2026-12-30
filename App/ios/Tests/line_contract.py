"""Issue synthetic BYOK envelopes with the repository implementation, without serving requests."""
from __future__ import annotations

import json
from pathlib import Path
import secrets
import subprocess
import sys
from types import SimpleNamespace

APP = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APP / "backend"))
from snow_app.public_security import issue_byok_credential, new_anonymous_id  # noqa: E402
from snow_app.relay_url import normalise_relay_base_url  # noqa: E402


def main() -> None:
    settings = SimpleNamespace(credential_key=secrets.token_bytes(32), byok_lifetime_hours=1)
    subject = new_anonymous_id()
    base, host = normalise_relay_base_url("https://relay.example.com:443/v1")
    cases = []
    for retention in ("tab", "2h", "24h", "3d", "7d", "30d"):
        for relay in (False, True):
            provider = "relay" if relay else "synthetic"
            for length in (8, 4096):
                credential, deadline = issue_byok_credential(
                    settings, anonymous_id=subject, provider=provider, api_key="x" * length,
                    relay_base=base if relay else None, retention=retention,
                )
                cases.append({
                    "provider": provider, "credential": credential, "model": "fixture", "retention": retention,
                    "expiresAt": int(deadline.timestamp() * 1000),
                    **({"relayBase": base, "relayHost": host} if relay else {}),
                })

    # Never pass envelopes as process arguments, log them, or write them to disk.
    script = """
        import { createIOSBridge } from './public_frontend/modules/ios-bridge.mjs';
        import { readFileSync } from 'node:fs';
        const lines = JSON.parse(readFileSync(0, 'utf8'));
        const win = {location: {href: 'https://snow.xiaob.dev/'},
            webkit: { messageHandlers: { projectSnowIOS: { postMessage() {} } } }};
        win.top = win;
        let line = null;
        win.ProjectSnowIOS = {version: 1, async call(action, args) {
          if (action === 'session') return true;
          if (action !== 'vault') throw Error('unexpected action');
          if (args.operation === 'load') return line;
          line = args.line || null;
          return true;
        }};
        const bridge = createIOSBridge(win);
        if (!await bridge.session(null)) throw Error('session');
        for (const item of lines) {
          const expected = item.retention !== 'tab';
          if (await bridge.saveLine(item) !== expected) throw Error('envelope decision');
          const read = await bridge.loadLine();
          if (expected ? read?.credential !== item.credential : read !== null) throw Error('restore');
          if (!await bridge.clearLine() || await bridge.loadLine() !== null) throw Error('revoke');
        }
        console.log('BYOK session response compatibility:', lines.length, 'synthetic cases');
    """
    subprocess.run(["node", "--input-type=module", "-e", script], cwd=APP, input=json.dumps(cases),
                   text=True, check=True)


if __name__ == "__main__":
    main()
