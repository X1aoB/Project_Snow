from __future__ import annotations

import json
from pathlib import Path
import unittest

APP_ROOT = Path(__file__).resolve().parents[1]


class V050SurfaceTests(unittest.TestCase):
    def test_landing_and_chat_surfaces_are_declared(self) -> None:
        html = (APP_ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
        router = (APP_ROOT / "frontend" / "ui-router.js").read_text(encoding="utf-8")
        application = (APP_ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
        self.assertIn("v0.5.0 · 本地测试版", html)
        self.assertIn('href="/immersive/"', html)
        self.assertNotIn('href="/assistant/"', html)
        self.assertIn('type="module" src="/app.js"', html)
        self.assertIn('rel="stylesheet" href="/styles.css"', html)
        self.assertIn('path === "/immersive"', router)
        self.assertNotIn('path === "/assistant"', router)
        self.assertNotIn("她们都在这里", html)
        self.assertNotIn("landing-character-marks", html)
        self.assertNotIn("character?.conversation ||", application)
        self.assertNotIn("character.conversation ||", application)

    def test_external_persona_plugin_is_not_a_project_snow_surface(self) -> None:
        html = (APP_ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
        application = (APP_ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
        self.assertNotIn('id="plugin-center"', html)
        self.assertNotIn('id="plugin-character"', html)
        self.assertNotIn('id="pair-codex"', html)
        self.assertNotIn("codex plugin add", html)
        self.assertIn('byId("chat-app").hidden = state.surface !== "immersive"', application)
        self.assertNotIn("/api/v1/persona/", application)
        self.assertNotIn("project_snow:plugin_", application)

    def test_immersive_visual_novel_assets_cover_all_scene_keys(self) -> None:
        scene_root = APP_ROOT / "frontend" / "assets" / "immersive" / "scenes"
        for key in (
            "generic",
            "quarters",
            "lounge",
            "training",
            "archive",
            "canteen",
            "observation",
            "medical",
            "corridor",
        ):
            asset = scene_root / f"{key}.svg"
            self.assertTrue(asset.exists(), key)
            source = asset.read_text(encoding="utf-8").casefold()
            self.assertIn("<defs>", source)
            self.assertIn("stroke=", source)


class DesktopSurfaceTests(unittest.TestCase):
    def test_desktop_opens_the_public_home_in_a_sandboxed_window(self) -> None:
        client = APP_ROOT / "client"
        package = json.loads((client / "package.json").read_text(encoding="utf-8"))
        lock = json.loads((client / "package-lock.json").read_text(encoding="utf-8"))
        self.assertEqual(package["version"], "2.1.0")
        self.assertEqual(lock["packages"][""]["version"], package["version"])
        self.assertEqual(package["main"], "main.js")
        self.assertNotIn("smoke.js", package["build"]["files"])
        main = (client / package["main"]).read_text(encoding="utf-8")
        window = (client / "shell/window.cjs").read_text(encoding="utf-8")
        policy = (client / "shell/policy.cjs").read_text(encoding="utf-8")
        resources = (client / "shell/resources.cjs").read_text(encoding="utf-8")
        self.assertIn('require("./shell/window.cjs")', main)
        self.assertIn("app.enableSandbox()", main)
        self.assertIn("await controller.connect()", main)
        self.assertIn('const ORIGIN = "https://snow.xiaob.dev"', resources)
        self.assertIn('const HOME = ORIGIN + "/"', policy)
        self.assertIn("await win.loadURL(HOME)", window)
        self.assertIn("contextIsolation: true", window)
        self.assertIn("nodeIntegration: false", window)
        self.assertIn("sandbox: true", window)
        self.assertIn("webSecurity: true", window)


if __name__ == "__main__":
    unittest.main()
