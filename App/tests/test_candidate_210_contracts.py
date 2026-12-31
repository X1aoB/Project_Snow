"""Exercise the actual environment normalizer with synthetic files, never a host deployment."""
import os
from pathlib import Path
from unittest.mock import patch

import pytest

from backend.snow_app.accounts.hosted_letters import config as background
from backend.snow_app.config import PublicSettings
from tests.test_dialogue_deployment import BASE_SETTINGS, build, builder, settings  # noqa: F401


FLAGS = Path(__file__).resolve().parents[1] / "ops/candidate-flags"
NEW = {
    "PUBLIC_BACKGROUND_LETTERS_ENABLED": "true",
    "PUBLIC_HEIM_CIRCLE_V1": "true",
    "PUBLIC_HEIM_AUTO_V1": "true",
    "PUBLIC_HEIM_AUTO_WORKER_V1": "true",
    "PUBLIC_WEATHER_V1": "true",
    "PUBLIC_WORLD_CIRCLE_V1": "true",
    "PUBLIC_WORLD_DIRECT_V1": "true",
    "PUBLIC_WORLD_REVIEW_V1": "false",
    "PUBLIC_IMAGE_INPUT_V1": "true",
    "PUBLIC_IMAGE_CHECK_V1": "true",
}


def application(output):
    with patch.dict(os.environ, {**settings(output), "PYTHON_DOTENV_DISABLED": "1"}, clear=True):
        return PublicSettings.from_environment()


def test_release_snapshot_uses_its_pinned_privacy_policy_in_both_directions(builder):
    source = BASE_SETTINGS
    for version, date in (("2.0.0", "2026-12-20"), ("2.1.0", "2026-12-30"), ("2.0.0", "2026-12-20")):
        template = (FLAGS / f"{version}.env").read_text("ascii")
        result, source = build(builder, source=source, override=template, release=version)
        assert result.returncode == 0
        snapshot = settings(source)
        assert snapshot["PUBLIC_PRIVACY_POLICY_VERSION"] == snapshot["PUBLIC_APP_VERSION"] == version
        assert snapshot["PUBLIC_PRIVACY_EFFECTIVE_AT"] == date
        assert source.count("PUBLIC_PRIVACY_POLICY_VERSION=") == source.count("PUBLIC_PRIVACY_EFFECTIVE_AT=") == 1


def test_candidate_template_and_frozen_snapshot_read_back_without_implicit_opt_ins(builder):
    template = (FLAGS / "2.1.0.env").read_text("ascii")
    previous = (FLAGS / "2.0.0.env").read_text("ascii")
    assert settings(template) == settings(previous) | NEW
    result, legacy = build(builder, override=previous)
    assert result.returncode == 0 and all(settings(legacy)[key] == "false" for key in NEW)
    result, frozen = build(builder, source=legacy, override=template)
    assert result.returncode == 0 and settings(template).items() <= settings(frozen).items()
    assert all(frozen.count(key + "=") == 1 for key in NEW)
    current = application(frozen)
    assert current.heim_circle_v1 and current.world_circle_v1 and current.world_direct_v1
    assert not current.world_review_v1 and not current.world_filter_path and not current.world_filter_sha256
    assert current.heim_auto_v1 and current.weather_v1 and current.heim_auto_worker_v1
    assert current.image_input_v1 and current.image_check_enabled
    assert background(current) == {"enabled": True, "notice_version": "background-letter-cost-1", "inbox": True}
    result, again = build(builder, source=frozen)
    assert result.returncode == 0 and again == frozen

    inverse = {k: "true" if v == "false" else "false" for k, v in NEW.items()}
    result, changed = build(builder, source=frozen, override="".join(f"{k}={v}\n" for k, v in inverse.items()))
    assert result.returncode == 0 and settings(changed) == settings(frozen) | inverse
    alternate = application(changed)
    assert not alternate.heim_circle_v1 and not alternate.world_circle_v1 and not alternate.world_direct_v1
    assert alternate.world_review_v1
    assert not (alternate.heim_auto_worker_v1 or alternate.heim_auto_v1 or alternate.weather_v1)
    assert not alternate.image_input_v1 and not alternate.image_check_v1
    assert not background(alternate)["enabled"]


@pytest.mark.parametrize("key", NEW)
def test_malformed_switch_does_not_overwrite_good_snapshot(builder, key):
    invalid = f"{key}=TRUE\n"
    for source, override in ((BASE_SETTINGS + invalid, None), (BASE_SETTINGS, invalid)):
        result, output = build(builder, source=source, override=override, existing="prior\n")
        assert result.returncode != 0 and output == "prior\n"
