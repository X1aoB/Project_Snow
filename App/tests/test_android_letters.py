"""Local Android consent using a genuine synthetic account and the public ASGI boundary."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

from backend.snow_app.accounts.android_letters import NOTICE, PATH
from backend.snow_app.proactive_message import _CONSENT_DOMAIN
from backend.snow_app.public_security import PublicSecurityError, open_byok_credential
from backend.snow_app.session_context import _verify
from tests.test_device_letters import DeviceFixture

CONSENT = "/public/v2/rendezvous/consent"
SEND = "/public/v2/letters"


class AndroidPermissionTests(DeviceFixture):
    async def sheet_android(self, line=None, duration="30d"):
        line = line or self.local
        response = await self.client.post(PATH + "/challenge", headers=self.headers, json=line)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(set(response.json()), {"nonce"})
        return {
            **{key: line[key] for key in ("credential", "model", "provider")},
            "model_session_id": line["installation_id"],
            "accepted_cost_notice": True,
            "notice_version": NOTICE,
            "local_nonce": response.json()["nonce"],
            "duration": duration,
        }

    async def accept_android(self, sheet):
        response = await self.client.post(CONSENT, headers=self.headers, json=sheet)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        grant = response.json()
        self.assertEqual(grant["duration"], sheet["duration"])
        self.assertEqual(grant["notice_version"], NOTICE)
        self.assertEqual(grant["model_session_id"], sheet["model_session_id"])
        return grant

    async def test_device_cost_grant_is_bound_to_letter_login_line_and_retained_envelope(self):
        sheet = await self.sheet_android()
        for invalid in (
            {"notice_version": "proactive-cost-2"},
            {"notice_version": "proactive-cost-3"},
            {"duration": "7d"},
            {"credential": self.line},
            {"credential": self.envelope()},
            {"provider": "other"},
            {"model": "other"},
            {"model_session_id": str(uuid4())},
            {"accepted_cost_notice": False},
            {"local_nonce": None},
        ):
            rejected = await self.client.post(CONSENT, headers=self.headers, json={**sheet, **invalid})
            self.assertIn(rejected.status_code, {400, 403, 409, 422})
        for headers in (
            {},
            {"Origin": self.headers["Origin"]},
            {**self.headers, "X-Snow-Record-Session": str(uuid4())},
        ):
            rejected = await self.client.post(CONSENT, headers=headers, json=sheet)
            self.assertIn(rejected.status_code, {400, 403, 409, 422})
        grant = await self.accept_android(sheet)
        with self.assertRaises(PublicSecurityError):
            _verify(self.settings, grant["consent_token"], _CONSENT_DOMAIN, 2048)
        issued = open_byok_credential(
            self.settings,
            anonymous_id=self.accounts.resolve(self.owner.token).subject_id,
            token=sheet["credential"],
            expected_provider=sheet["provider"],
        )
        expires = datetime.fromisoformat(grant["expires_at"])
        self.assertGreater(expires, self.accounts.now() + timedelta(days=7))
        self.assertLessEqual(expires, datetime.fromtimestamp(issued["exp"], UTC))
        self.assertIsNotNone(self.store.credential_revoked_before(self.subject))
        repeated = await self.client.post(CONSENT, headers=self.headers, json=sheet)
        self.assertEqual(repeated.status_code, 403)

        regular = {key: value for key, value in sheet.items() if key != "local_nonce"}
        regular.update(notice_version="proactive-cost-3", duration="7d")
        ordinary = await self.client.post(CONSENT, headers=self.headers, json=regular)
        self.assertEqual(ordinary.status_code, 200)
        body = {**self.body(grant), **{key: sheet[key] for key in ("credential", "model", "notice_version")}}
        for invalid in (
            {"notice_version": "proactive-cost-3"},
            {"model": "other"},
            {"provider": "other"},
            {"model_session_id": str(uuid4())},
            {"credential": self.envelope()},
            {"consent_token": ordinary.json()["consent_token"]},
            {"look_id": "look-example"},
        ):
            rejected = await self.client.post(SEND, headers=self.headers, json={**body, **invalid})
            self.assertIn(rejected.status_code, {400, 403, 409, 422})
        mismatch = await self.client.post(
            SEND, headers={**self.headers, "X-Snow-Record-Session": str(uuid4())}, json=body
        )
        self.assertEqual(mismatch.status_code, 409)
        wrong_route = await self.client.post(
            "/public/v2/rendezvous/message",
            headers=self.headers,
            json={**body, "notice_version": "proactive-cost-3", "rendezvous_id": str(uuid4())},
        )
        self.assertIn(wrong_route.status_code, {400, 403, 409, 422})
        self.model.assert_not_awaited()
        delivered = await self.client.post(SEND, headers=self.headers, json=body)
        self.assertEqual(delivered.status_code, 200)
        self.assertEqual(delivered.json()["status"], "completed")
        self.store.revoke_credentials(self.subject, revoked_before=self.accounts.now() + timedelta(seconds=1))
        blocked = await self.client.post(
            SEND, headers=self.headers, json={**body, "request_id": str(uuid4()), "character_id": self.other}
        )
        self.assertEqual(blocked.status_code, 422)
        self.assertEqual(blocked.json()["detail"]["code"], "invalid_proactive_authorization")
        blocked = await self.client.post(CONSENT, headers=self.headers, json=sheet)
        self.assertEqual(blocked.status_code, 409)
        self.assertEqual(blocked.json()["detail"]["code"], "line_expired")
        replay = await self.client.post(
            SEND,
            headers={**self.headers, "X-Snow-Recovery-Only": "1"},
            json={**body, "credential": "", "consent_token": ""},
        )
        self.assertEqual(replay.status_code, 200)
        self.assertTrue(replay.json()["idempotent_replay"])
        self.assertEqual(delivered.json()["message_id"], replay.json()["message_id"])
        self.model.assert_awaited_once()

    async def test_each_retained_envelope_is_bounded_and_a_tab_is_never_allowed(self):
        for hours, duration in ((2, "2h"), (24, "24h"), (72, "3d"), (168, "7d"), (720, "30d")):
            line = {**self.local, "installation_id": str(uuid4()), "credential": self.envelope(duration)}
            sheet = await self.sheet_android(line, duration)
            grant = await self.accept_android(sheet)
            delta = datetime.fromisoformat(grant["expires_at"]) - self.accounts.now()
            self.assertLessEqual(delta, timedelta(hours=hours, seconds=20))
            self.assertGreater(delta, timedelta(hours=hours - 1))
        for credential in (self.envelope("tab"), self.line):
            response = await self.client.post(
                PATH + "/challenge", headers=self.headers, json={**self.local, "credential": credential}
            )
            self.assertIn(response.status_code, {400, 403, 409, 422})
        self.model.assert_not_awaited()

    async def test_revoke_during_confirmation_and_expiry_cannot_reactivate_the_sheet(self):
        sheet = await self.sheet_android()
        stopped = await self.client.post(PATH + "/revoke", headers=self.headers, json=self.installation)
        self.assertEqual(stopped.status_code, 200)
        denied = await self.client.post(CONSENT, headers=self.headers, json=sheet)
        self.assertEqual(denied.status_code, 403)
        fresh = await self.sheet_android()
        self.clock.pass_time(minutes=6)
        expired = await self.client.post(CONSENT, headers=self.headers, json=fresh)
        self.assertEqual(expired.status_code, 403)
        self.model.assert_not_awaited()

    async def test_missing_retention_metadata_fails_closed_without_an_internal_error(self):
        with patch(
            "backend.snow_app.accounts.device_letters.open_byok_credential",
            return_value={"ret": "30d", "exp": int(self.accounts.now().timestamp()) + 5000},
        ):
            response = await self.client.post(PATH + "/challenge", headers=self.headers, json=self.local)
        self.assertEqual(response.status_code, 409)
        self.model.assert_not_awaited()
