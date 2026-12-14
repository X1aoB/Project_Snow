"""Credential issuance in the loopback preview and the normal production boundary."""
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from backend.snow_app.public_main import create_app
from scripts.serve_communicator_200 import install_preview_access, preview_byok_origin
from tests.test_public_api import _settings

ORIGIN = "http://127.0.0.1:8878"
BYOK = {"provider":"openai","api_key":"synthetic-preview-placeholder","turnstile_token":"",
        "accepted_transit_notice":True,"accepted_cost_notice":True,"accepted_local_history_notice":True}


@pytest.mark.parametrize("dev,preview,expected", [(False,True,403),(True,False,403),(True,True,200)])
def test_new_byok_subject_requires_production_verification(dev, preview, expected):
    settings = replace(_settings(), public_origin=ORIGIN, development_origins=(), allow_insecure_dev=dev)
    app = create_app(settings)
    if preview:
        install_preview_access(app, ORIGIN)
    with TestClient(app,base_url=ORIGIN,client=("127.0.0.1",12345)) as client:
        res = client.post("/public/v1/byok/session",headers={"Origin":ORIGIN},json=BYOK)
        assert res.status_code == expected
        if expected == 403:
            assert res.json()["detail"]["code"] == "turnstile_required"
        else:
            assert res.json()["stored"] is False
            assert res.json()["credential"]
            result=client.post("/public/v1/byok/session",headers={"Origin":"https://example.invalid"},json=BYOK)
            assert result.status_code==403


@pytest.mark.parametrize("server,peer,host", [("0.0.0.0","127.0.0.1","127.0.0.1"),("127.0.0.1","192.0.2.7","127.0.0.1"),
                                          ("127.0.0.1","127.0.0.1","example.invalid")])
def test_preview_scope_is_bound_to_socket_and_host(server, peer, host):
    request=Request({"type":"http","method":"POST","scheme":"http","path":"/public/v1/byok/session",
                     "server":(server,8878),"client":(peer,3210),"query_string":b"",
                     "headers":[(b"host",f"{host}:8878".encode()),(b"origin", ORIGIN.encode())]})
    assert not preview_byok_origin(request,ORIGIN)
