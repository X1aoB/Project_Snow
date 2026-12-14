"""Synthetic transports only. Tests never contact a provider or discover a real secret."""
from dataclasses import replace
import hashlib
import json
from uuid import uuid4

import pytest

from backend.snow_app.voice_pay.providers import AudioCache, BailianProvider, FakeSpeechProvider, LocalBridgeProvider, ProviderStatement
from backend.snow_app.voice_pay.rights import authorize_voice, verify_line
from backend.snow_app.voice_v1.registry import load_registry
from backend.snow_app.voice_v1.security import ReplySigner, Voice, VoiceError

CID = "123400000001"


@pytest.fixture
def local_voice(tmp_path):
    # Private transport code is available only in the separate loopback companion.
    pytest.importorskip("scripts.local_communicator_voice", reason="optional local voice companion unavailable")
    from scripts.local_communicator_voice.bridge import Bridge
    from scripts.local_communicator_voice.test_bridge import CID as fixture_id, Fake, ROSTER

    assert fixture_id == CID
    endpoint = Fake()
    bridge = Bridge(ROSTER, endpoint, tmp_path / "bridge")
    return endpoint, bridge, LocalBridgeProvider(bridge)


def signed():
    signer = ReplySigner(b"v"*32)
    args = dict(subject="a"*64, character_id=CID, text="测试句。")
    token = signer.issue_server_reply(**args, request_id=str(uuid4()), utterance_index=0)
    return verify_line(signer, **args, attestation=token)


def voice():
    return Voice("operator-alias", CID, "fake", "qwen-audio-3.1-tts-plus", "authorized",
                 "e"*64, "synthetic-voice", ("a"*64, "b"*64))


@pytest.mark.parametrize("kind,proofs", [
    ("private_clone", ("c"*64, "d"*64)), ("designed", ("c"*64, "d"*64)),
    ("authorized", ()), ("authorized", ("c"*64,)), ("authorized", ("c"*64, "c"*64)),
    ("authorized", ("c"*64, "malformed")),
])
def test_paid_requires_both_independent_proofs_even_for_fake_calls(kind, proofs):
    fake = FakeSpeechProvider()
    with pytest.raises(VoiceError, match="voice_rights_required"):
        fake.synthesize(signed(), replace(voice(), kind=kind, authorization_sha256=proofs))
    assert fake.calls == 0


def test_unsigned_text_or_receipt_for_another_owner_never_reaches_provider():
    signer = ReplySigner(b"s"*32)
    args = dict(subject="a"*64, character_id=CID, text="合成脚本")
    proof = signer.issue_server_reply(**args, request_id=str(uuid4()), utterance_index=0)
    for changes in ({"text": "改写"}, {"subject": "b"*64}, {"character_id": "other"}):
        with pytest.raises(VoiceError):
            verify_line(signer, **(args | changes), attestation=proof)
    with pytest.raises(VoiceError):
        FakeSpeechProvider().synthesize(args, voice())


def test_cache_byte_ceiling_expiry_and_owner_binding():
    tick = [0]
    cache = AudioCache(ttl=10, max_bytes=5, now=lambda: tick[0])
    key = ("payer", "binding", "line")
    cache.put(key, b"wav")
    for key_part in (("other", "binding", "line"), ("payer", "other", "line")):
        assert cache.get(key_part) is None
    assert cache.get(key) == b"wav"
    cache.put(("b",), b"xyz")
    assert cache.get(key) is None
    cache.put(("oversize",), b"a"*6)
    assert cache.get(("oversize",)) is None
    tick[0] = 10
    assert cache.get(("b",)) is None


def test_bridge_uses_signed_line_verified_usage_and_marks_audio(local_voice):
    endpoint, bridge, provider = local_voice
    endpoint.usage = lambda operation, text: 3 if operation in endpoint.items and text == "测试句。" else None
    line = signed()
    local = replace(voice(), kind="private_clone", provider="local", authorization_sha256=())
    with pytest.raises(VoiceError):
        authorize_voice(local)
    result = provider.synthesize(line, local)
    assert result.billable_characters == 3 and b"AI-generated" in result.audio
    assert len(endpoint.posts) == 1
    endpoint.usage = lambda *_: (_ for _ in ()).throw(ValueError())
    with pytest.raises(VoiceError, match="voice_result_unknown"):
        provider.synthesize(signed(), local)
    assert len(endpoint.posts) == 2
    endpoint.failure = "before"
    with pytest.raises(VoiceError, match="voice_not_submitted"):
        provider.synthesize(signed(), local)


@pytest.fixture
def host(tmp_path):
    docs = {}
    for party in ("performer", "game_owner"):
        proof = (party + "-synthetic").encode()
        (tmp_path / party).write_bytes(proof)
        docs[party] = {"path": party, "sha256": hashlib.sha256(proof).hexdigest()}
    key = tmp_path / "host"
    key.write_text(json.dumps({"api_key": "synthetic-key", "workspace_id": "synthetic-workspace"}))
    item = dict(key="alias", character_id=CID, model=voice().model, provider="qwen",
                provider_voice=voice().model+"-synthetic", kind="authorized",
                source_sha256="c"*64, authorizations=docs)
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps({"schema": "project-snow-voice-registry-1", "voices": [item]}))
    return registry, key, load_registry(registry)[0]


class SyntheticSocket:
    def __init__(self, *, interrupt=False):
        self.interrupt = interrupt
        self.sent = []
        self.reads = 0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def send(self, data):
        self.sent.append(json.loads(data))

    def recv(self, timeout):
        assert timeout > 0
        task = self.sent[0]["header"]["task_id"]
        self.reads += 1
        if self.reads == 2:
            if self.interrupt:
                raise TimeoutError("private exception")
            return bytes(16)
        kind = "task-started" if self.reads == 1 else "task-finished"
        return json.dumps({"header": {"task_id": task, "event": kind}, "payload": {"usage": {"characters": 4}}})


def test_host_transport_reads_host_secret_once_and_rechecks_files_before_dispatch(host, tmp_path):
    registry, key, item = host
    socket = SyntheticSocket()
    connects = []

    def connect(url, **options):
        assert url == "wss://synthetic-workspace.cn-beijing.maas.aliyuncs.com/api-ws/v1/inference"
        assert options["additional_headers"]["Authorization"] == "Bearer synthetic-key"
        connects.append(True)
        return socket

    provider = BailianProvider(registry_path=registry, secret_path=key, connect=connect)
    line = signed()
    result = provider.synthesize(line, item)
    assert result.billable_characters == 4 and b"AI-generated" in result.audio
    assert [p["header"]["action"] for p in socket.sent] == ["run-task", "continue-task", "finish-task"]
    (tmp_path / "performer").write_text("changed")
    with pytest.raises(VoiceError, match="voice_rights_required"):
        provider.validate_voice(item)
    with pytest.raises(VoiceError, match="voice_not_submitted"):
        provider.synthesize(line, item)
    assert len(connects) == 1


def test_transport_lost_after_text_never_retries(host):
    registry, key, item = host
    socket = SyntheticSocket(interrupt=True)
    provider = BailianProvider(registry_path=registry, secret_path=key, connect=lambda *a, **k: socket)
    with pytest.raises(VoiceError, match="^voice_result_unknown$"):
        provider.synthesize(signed(), item)
    assert [p["header"]["action"] for p in socket.sent].count("continue-task") == 1


def test_local_preflight_offline_or_over_cap_releases_only_a_fresh_request(local_voice):
    endpoint, bridge, provider = local_voice
    item = replace(voice(), kind="private_clone", provider="local", authorization_sha256=())
    endpoint.remaining = "0"
    with pytest.raises(VoiceError, match="^voice_not_submitted$"):
        provider.synthesize(signed(), item)
    assert not endpoint.posts
    endpoint.remaining = "3"
    endpoint.failure = "lost"
    uncertain = signed()
    with pytest.raises(VoiceError, match="^voice_result_unknown$"):
        provider.synthesize(uncertain, item)
    def offline():
        raise ConnectionError("disconnected")
    endpoint.connect = offline
    with pytest.raises(VoiceError, match="^voice_not_submitted$"):
        provider.synthesize(signed(), item)
    with pytest.raises(VoiceError, match="^voice_result_unknown$"):
        provider.synthesize(uncertain, item)
    assert len(endpoint.posts) == 1


def test_local_read_statement_matches_the_original_receipt_without_new_dispatch(local_voice):
    endpoint, bridge, provider = local_voice
    item = replace(voice(), kind="private_clone", provider="local", authorization_sha256=())
    line = signed()
    with pytest.raises(VoiceError, match="voice_statement_unavailable"):
        provider.read_statement(line, item)
    assert not bridge.directory.exists() and not endpoint.routes
    endpoint.failure = "lost"
    with pytest.raises(VoiceError, match="voice_result_unknown"):
        provider.synthesize(line, item)
    exact_operation = endpoint.posts[0]["request_id"]
    # A reply lost between the POST and the bridge journal still has an
    # authenticated completion and an independently verified operator statement.
    def read_only(method, route, payload=None):
        assert method == "GET" and route == "/history"
        return {"items":[{"request_id":exact_operation,"status":"completed","cached":False}]}
    endpoint.request = read_only
    def verified(operation, text):
        assert operation == exact_operation and text == line.text
        return ProviderStatement(17, "c"*64)
    endpoint.statement = verified
    evidence = provider.read_statement(line, item)
    assert evidence.billable_characters == 17 and len(evidence.evidence_sha256) == 64
    assert evidence == provider.read_statement(line, item)
    for other in (replace(line, text="别的台词"), replace(line, subject="b"*64), signed()):
        with pytest.raises(VoiceError, match="voice_statement_unavailable"):
            provider.read_statement(other, item)
    endpoint.request = lambda *_: {"items":[]}
    with pytest.raises(VoiceError, match="voice_statement_unavailable"):
        provider.read_statement(line, item)
    assert len(endpoint.posts) == 1
