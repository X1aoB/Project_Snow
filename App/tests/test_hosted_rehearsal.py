"""Offline guard tests, plus an explicit opt-in complete isolated PostgreSQL run."""
import json
import os
import subprocess
import sys
from collections import Counter

import httpx
import pytest

from scripts import rehearse_hosted_210 as drill


def test_only_the_new_cluster_can_receive_migrations_or_test_roles(tmp_path, monkeypatch):
    monkeypatch.setattr(drill, "APP", tmp_path)
    root = tmp_path / "runtime/hosted-210-test"
    root.mkdir(parents=True)
    data = root / "cluster"
    receipt = dict(app=str(tmp_path), data=str(data), tool_root=str(tmp_path), port=drill.PORT,
                   host=drill.HOST)
    marker = root / "cluster-owner.json"
    marker.write_text(json.dumps(receipt), encoding="utf-8")
    identity = [str(data), drill.HOST, drill.PORT, drill.OWNER, "postgres", "off"]
    drill._check_cluster(root, tmp_path, identity)
    for index, bad in enumerate((str(root), "other.invalid", 5432, "owner", "shared", "on")):
        changed = identity.copy()
        changed[index] = bad
        with pytest.raises(RuntimeError, match="cluster ownership"):
            drill._check_cluster(root, tmp_path, changed)
    marker.write_text(json.dumps(receipt | {"port": 5432}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="cluster ownership"):
        drill._check_cluster(root, tmp_path, identity)


def test_weather_transport_does_not_accept_secrets_or_other_endpoints():
    url = "https://api.open-meteo.com/v1/forecast"
    params = dict(latitude="31.2", longitude="121.5", current="weather_code,temperature_2m",
                  timeformat="unixtime")
    counts = Counter()
    for request in (httpx.Request("GET", url, params=params, headers={"Cookie": "synthetic"}),
                    httpx.Request("GET", url, params=params | {"account": "synthetic"}),
                    httpx.Request("GET", "https://example.invalid", params=params),
                    httpx.Request("POST", "https://api.openai.com/v1/chat/completions")):
        with pytest.raises(RuntimeError):
            drill._reply("api", counts, request)
    assert not counts
    response = drill._reply("api", counts, httpx.Request("GET", url, params=params))
    assert response.json()["current"]["weather_code"] == 61 and counts == {"weather": 1}


def test_never_falls_back_to_an_inherited_database(tmp_path):
    env = dict(os.environ, TEST_POSTGRES_URL="secret-marker", PUBLIC_DATABASE_URL="secret-marker")
    result = subprocess.run([sys.executable, "-I", "-B", drill.__file__, "--postgres-bin", tmp_path],
                            cwd=drill.APP, env=env, capture_output=True, timeout=20)
    assert result.returncode == 1 and b"Rehearsal failed" in result.stderr
    assert b"secret-marker" not in result.stderr and not result.stdout


@pytest.mark.skipif(not os.environ.get("SNOW_HOSTED_PG_BIN"), reason="explicit temporary PostgreSQL required")
def test_independent_services_on_a_new_cluster():
    result = subprocess.run([sys.executable, "-I", "-B", drill.__file__, "--postgres-bin",
                             os.environ["SNOW_HOSTED_PG_BIN"]], cwd=drill.APP,
                            capture_output=True, timeout=240, check=True)
    report = json.loads(result.stdout)
    assert report["synthetic"] and report["expired_and_revoked"] and report["heartbeat_ttl"] == 45
    assert report["weather_lookups"] == 30 and report["letters"] == report["heim_posts"] == 1
    assert report["mock_http"] == {
        "api": {"weather": 1}, "heim": {"weather": 1, "model": 1}, "letters": {"model": 1},
    }
    assert b"postgresql" not in result.stdout and b"credential" not in result.stdout
