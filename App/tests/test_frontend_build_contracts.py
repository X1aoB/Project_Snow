"""The list of files the production build renames, and how much the first screen may weigh."""
import json
import shutil
from pathlib import Path

import pytest

from backend.snow_app.config import PublicSettings
from scripts import build_asset_manifest, measure_first_screen
from scripts.fingerprint_public_frontend import ANDROID_LETTER_FALLBACK, fingerprint

APP = Path(__file__).resolve().parents[1]


def test_the_checked_in_list_matches_the_files():
    saved = json.loads((APP / "public_frontend/assets-manifest.json").read_text(encoding="utf-8"))
    assert saved == build_asset_manifest.build(), "run App/scripts/build_asset_manifest.py"


def test_first_screen_stays_below_the_limit_of_1_x():
    sizes = measure_first_screen.first_screen()
    assert {"/index.html", "/sky.css", "/app.js", "/ui/home.js"} <= set(sizes)
    assert sum(sizes.values()) <= measure_first_screen.LIMIT == 192_594


def test_every_place_names_the_same_release_and_privacy_date(monkeypatch):
    for name in ("PUBLIC_APP_VERSION", "PUBLIC_PRIVACY_POLICY_VERSION", "PUBLIC_PRIVACY_EFFECTIVE_AT"):
        monkeypatch.delenv(name, raising=False)
    version = json.loads((APP / "config/public_frontend_release.json").read_text(encoding="utf-8"))["current_version"]
    policy, date = PublicSettings.privacy_policy_version, PublicSettings.privacy_effective_at
    assert f"{date} 更新，适用于 {policy}</p>" in (APP / "public_frontend/privacy/index.html").read_text(encoding="utf-8")
    written = [f"PUBLIC_PRIVACY_POLICY_VERSION={policy}", f"PUBLIC_PRIVACY_EFFECTIVE_AT={date}"]
    example = (APP / "ops/public.env.example").read_text(encoding="utf-8").splitlines()
    assert {f"PUBLIC_APP_VERSION={version}", *written} <= set(example)
    assert f"PUBLIC_APP_VERSION={version}" in (APP / ".env.example").read_text(encoding="utf-8").splitlines()
    script = (APP / "ops/deploy.sh").read_text(encoding="utf-8")
    assert all(script.count(f"'{line}'") == 1 for line in written)
    source = (APP / "backend/snow_app/config.py").read_text(encoding="utf-8")
    assert f'"PUBLIC_APP_VERSION", "{version}"' in source and source.count(f'"{policy}"') >= 2 and source.count(f'"{date}"') == 2
    assert (APP / f"ops/candidate-flags/{version}.env").is_file()


@pytest.fixture
def small_app(tmp_path):
    pages = tmp_path / "public_frontend"
    (pages / "privacy").mkdir(parents=True)
    (pages / "assets/avatars").mkdir(parents=True)
    for name in build_asset_manifest.PICTURES:
        (pages / name).write_bytes(b"picture")
    for name in build_asset_manifest.TOOLS:
        (pages / name).parent.mkdir(parents=True, exist_ok=True)
        (pages / name).write_text("export const tool = 1;")
    shutil.copytree(APP / "frontend/shared/brand", tmp_path / "frontend/shared/brand")
    (pages / "index.html").write_text('<script type="module" src="/app.js"></script>')
    (pages / "privacy/index.html").write_text("<head></head>")
    (pages / "app.js").write_text('import { one } from "/ui/one.js"; export const later = () => import("/ui/two.js");')
    (pages / "ui").mkdir()
    (pages / "ui/one.js").write_text("export const one = 1;")
    (pages / "ui/two.js").write_text('import { one } from "./one.js"; export default one;')
    return tmp_path


def test_dependencies_come_first_also_when_they_are_loaded_later(small_app):
    listed = [item["public_url"] for item in build_asset_manifest.build(small_app)["assets"]]
    assert listed.index("/ui/one.js") < listed.index("/ui/two.js") < listed.index("/app.js")


def test_a_file_nobody_loads_and_a_circle_are_refused(small_app):
    (small_app / "public_frontend/ui/lost.js").write_text("export {};")
    with pytest.raises(ValueError, match="/ui/lost.js"):
        build_asset_manifest.build(small_app)
    (small_app / "public_frontend/ui/lost.js").unlink()
    (small_app / "public_frontend/ui/one.js").write_text('import "/ui/two.js"; export const one = 1;')
    with pytest.raises(ValueError, match="load each other"):
        build_asset_manifest.build(small_app)


def test_the_real_pages_are_renamed_completely(tmp_path):
    for part in ("public_frontend", "frontend/shared", "frontend/assets/immersive"):
        shutil.copytree(APP / part, tmp_path / part)
    names = fingerprint(tmp_path)["assets"]
    index = (tmp_path / "public_frontend/index.html").read_text(encoding="utf-8")
    assert index.count("<script>" + ANDROID_LETTER_FALLBACK + "</script>") == 1
    assert index.index(ANDROID_LETTER_FALLBACK) < index.index('id="snow-app-entry"')
    assert ANDROID_LETTER_FALLBACK not in (tmp_path / "public_frontend/privacy/index.html").read_text("utf-8")
    built = {url: (tmp_path / "public_frontend" / new.lstrip("/")).read_text(encoding="utf-8") for url, new in names.items() if url.endswith((".js", ".mjs", ".css"))}
    for url, text in built.items():
        left = build_asset_manifest.references(text, url, set(names))
        assert left == set(), f"{url} still points to {left}"
