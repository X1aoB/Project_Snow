"""Local-only launch mode must not inherit the private copy's cookies, keys or voice settings."""
import hashlib
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from scripts import serve_communicator_200 as communicator
from scripts import serve_local_200 as launcher
from scripts.serve_communicator_200 import install_preview_access
from scripts.serve_local_200 import LETTERS, environment, isolated_origin, let_the_demo_write, offline_network


def test_offline_uses_its_own_origin_and_refuses_credentials(tmp_path):
    settings = environment(tmp_path, None, "off")
    assert settings["PUBLIC_VOICE_DRAW_V1"] == settings["PUBLIC_VOICE_BILLING_V1"] == "false"
    assert "PUBLIC_VOICE_LIBRARY_ROOT" not in settings
    app = FastAPI()
    origin = "http://localhost:8888"

    @app.get("/public/v1/config")
    async def config():
        return {"group_chat": {}}

    install_preview_access(app, origin, offline=True)
    with TestClient(isolated_origin(app, origin), base_url=origin) as visitor:
        ready = visitor.head("/_local/preview-ready")
        assert ready.status_code == 204 and ready.headers["x-snow-offline"] == "2.0.0"
        assert "set-cookie" not in ready.headers
        config = visitor.get("/public/v1/config")
        assert config.json() == {"group_chat": {"local_preview": True}, "offline_preview": True,
                                 "offline_openers": list(communicator.OFFLINE_OPENERS)}
        policy = config.headers["content-security-policy"]
        assert "https:" not in policy and "connect-src 'self';" in policy and "frame-src 'none';" in policy
        assert config.headers["cache-control"] == "no-store"
        assert visitor.post("/public/v1/byok/session").status_code == 403
        assert visitor.post("/public/v1/feedback").status_code == 403
        wrong = {"Host": "127.0.0.1:8888"}
        response = visitor.get("/public/v1/config", headers=wrong, follow_redirects=False)
        assert response.status_code == 307 and response.headers["location"] == origin + "/"
        assert "set-cookie" not in response.headers
        assert visitor.post("/public/v2/account/code", headers=wrong).status_code == 403


def test_guide_covers_the_roster_and_only_uses_stage_motion_in_person():
    assert set(communicator.OFFLINE_MOMENTS) == set(LETTERS)
    prompt = next(iter(communicator.OFFLINE_OPENERS))
    answers = {communicator.offline_turn(name, prompt, "text")[0] for name in LETTERS}
    assert len(answers) == len(LETTERS) == 22
    for cue, (_, expression, motion) in communicator.OFFLINE_OPENERS.items():
        text, face, move = communicator.offline_turn("里芙", cue, "in_person")
        assert text and (face, move) == (expression, motion)
        assert communicator.offline_turn("里芙", cue, "text") == (text, "neutral", "none")
    assert communicator.offline_turn("里芙", "  你刚刚在忙什么?  ", "text")[0] in answers
    assert communicator.offline_turn("里芙", "普通合成样例", "text") is None
    assert communicator.offline_turn("苔丝", "晚安，明天见。", "in_person")[1] == "relieved"
    assert communicator.offline_turn("苔丝", "你脸红了。", "in_person")[1] == "embarrassed"
    assert communicator.offline_turn("苔丝", "你脸红了。", "text") is None


def test_offline_encounter_follows_the_most_recent_speaker_in_the_same_channel_only():
    from types import SimpleNamespace
    for opening, reply in communicator.OFFLINE_ENCOUNTERS:
        turn = SimpleNamespace(content=opening, role="assistant", communication_channel="in_person")
        chat = SimpleNamespace(recent_history=[turn], communication_channel="in_person")
        assert communicator.offline_continuation(chat) == reply
        chat.communication_channel = "text"
        assert communicator.offline_continuation(chat) is None
        chat.communication_channel = "in_person"
        chat.recent_history.append(SimpleNamespace(content=reply, role="assistant", communication_channel="in_person"))
        assert communicator.offline_continuation(chat) is None


def test_offline_keeps_event_loop_wakeup_but_blocks_external_requests():
    offline_network("socket.connect", (None, ("127.0.0.1", 54321)))
    with pytest.raises(PermissionError):
        offline_network("socket.connect", (None, ("external.invalid", 443)))
    with pytest.raises(PermissionError):
        offline_network("socket.getaddrinfo", ("external.invalid", 443))


def test_standalone_preview_keeps_account_settings_together(tmp_path, monkeypatch):
    env = {"PUBLIC_ACCOUNT_KEYS": "not-a-real-key", "PUBLIC_VOICE_LIBRARY_ROOT": "unrelated",
           "PUBLIC_VOICE_DRAW_V1": "true", "PUBLIC_CLOUD_OBJECT_ROOT": "unrelated"}
    monkeypatch.setattr(communicator, "os", SimpleNamespace(environ=env))
    monkeypatch.setattr(communicator, "prepare_data", lambda *_: tmp_path)
    args = SimpleNamespace(port=8888, data_root=tmp_path, data_archive=tmp_path, media=tmp_path,
                           stickers=tmp_path, spine=tmp_path)
    communicator.environment(args)
    assert env["PUBLIC_ACCOUNTS_V1"] == env["PUBLIC_CLOUD_RECORDS_V1"] == "false"
    assert env["PUBLIC_VOICE_DRAW_V1"] == "false"
    assert not {"PUBLIC_ACCOUNT_KEYS", "PUBLIC_VOICE_LIBRARY_ROOT", "PUBLIC_CLOUD_OBJECT_ROOT"} & env.keys()
    args.offline, args.extra_environment = True, environment(tmp_path, None, "off")
    assert communicator.environment(args) == "http://localhost:8888"
    args.isolated_review = True
    assert communicator.environment(args) == "http://snow-preview-8888.localhost:8888"
    assert env["PUBLIC_ORIGIN"] == "http://snow-preview-8888.localhost:8888"
    args.isolated_review = False
    assert env["PUBLIC_ACCOUNTS_V1"] == env["PUBLIC_CLOUD_RECORDS_V1"] == "true"
    assert env["PUBLIC_ACCOUNT_KEYS"] == args.extra_environment["PUBLIC_ACCOUNT_KEYS"]
    assert env["PUBLIC_VOICE_V1"] == env["PUBLIC_VOICE_DRAW_V1"] == "false"


def test_demo_recovery_uses_the_regular_read_only_route():
    app = FastAPI()
    app.state.chat_service = SimpleNamespace(characters=lambda: [
        {"character_id": str(index), "display_name": name} for index, name in enumerate(LETTERS)
    ])
    let_the_demo_write(app)

    @app.post("/public/v2/letters")
    async def read_cached_result():
        return {"checked": True}

    with TestClient(app) as client:
        reply = client.post("/public/v2/letters", json={"model": communicator.DEMO_MODEL},
                            headers={"X-Snow-Recovery-Only": "1"})
        assert reply.json() == {"checked": True}


def test_offline_copy_requires_the_expected_release_index(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher, "APP", tmp_path)
    external = tmp_path / "source/fixture"
    local = tmp_path / "runtime/preview-packages/fixture"
    digest = hashlib.sha256(b"expected").hexdigest()
    for path in (external, local):
        path.mkdir(parents=True)
        (path / "SHA256SUMS").write_bytes(b"expected")
        assert launcher.offline_package(external, digest) == path
    (local / "SHA256SUMS").write_bytes(b"different")
    with pytest.raises(ValueError, match="package index"):
        launcher.offline_package(external, digest)
    monkeypatch.setattr(launcher, "PLACEHOLDER_ART", external)
    (external / "manifest.json").write_bytes(b"{}")
    assert launcher.painted_art(allow_placeholder=False) is None
@pytest.mark.parametrize("args", [
    ["--feedback-review"], ["--feedback-review","--connected"],
    ["--feedback-review","--offline","--voice","demo"],
    ["--feedback-review","--offline","--state","forbidden"],
    ["--feedback-review","--offline","--port","8903"],
    ["--isolated-review","--connected","--port","8888"],
    ["--isolated-review","--offline","--feedback-review","--port","8904"],
    ["--isolated-review","--offline"],
    ["--isolated-review","--offline","--port","8888","--voice","demo"],
])
def test_feedback_is_only_the_isolated_offline_origin(monkeypatch,args):
    monkeypatch.setattr("sys.argv",["launcher",*args])
    with pytest.raises(SystemExit) as error:
        launcher.main()
    assert error.value.code==2
