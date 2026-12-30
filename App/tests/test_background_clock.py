"""Conditional offline quiet-hour changes never start or extend a paid grant."""
import asyncio

from backend.snow_app.accounts.hosted_letters import PATH
from tests.test_background_letters import BackgroundFixture


class BackgroundClockTests(BackgroundFixture):
    async def start(self):
        self.versioned = {**self.headers, "X-Snow-Letter-Clock": "1"}
        response = await self.client.post(PATH, headers=self.versioned, json=await self.consent())
        self.assertEqual(response.status_code, 200)
        issued = response.json()
        self.assertEqual(issued, await self.status_v2(**self.versioned))
        self.assertEqual(await self.status_v2(), {k: v for k, v in issued.items() if not k.startswith("clock_")})
        self.assertNotIn("grant_id", issued)
        return issued

    def change(self, issued, quiet, **extra):
        return self.client.post(PATH + "/clock", headers={**self.versioned, "X-Snow-Quiet": quiet},
                                json={"clock_scope": issued["clock_scope"],
                                      "expected_revision": issued["clock_revision"], **extra})

    async def test_retries_are_bound_to_original_grant_even_for_same_expiry(self):
        issued = await self.start()
        target = "21:00-06:00"
        first = await self.change(issued, target)
        self.assertEqual(first.status_code, 200)
        applied = first.json()
        self.assertEqual(applied["quiet"], target)
        self.assertEqual(applied["expires_ms"], issued["expires_ms"])
        self.assertEqual(applied["clock_scope"], issued["clock_scope"])
        self.assertNotEqual(applied["clock_revision"], issued["clock_revision"])
        self.assertEqual((await self.change(issued, target)).json(), applied)
        await self.stop()
        self.assertEqual((await self.change(issued, target)).status_code, 409)
        renewed = await self.start()
        self.assertEqual(renewed["expires_ms"], issued["expires_ms"])
        self.assertNotEqual(renewed["clock_scope"], issued["clock_scope"])
        self.assertEqual((await self.change(issued, target)).status_code, 409)
        self.assertEqual(await self.status_v2(**self.versioned), renewed)
        self.model.assert_not_awaited()

    async def test_racing_edits_preserve_winner_and_old_client_shape(self):
        issued = await self.start()
        responses = await asyncio.gather(self.change(issued, "21:00-06:00"), self.change(issued, "20:00-08:00"))
        self.assertEqual(sorted(r.status_code for r in responses), [200, 409])
        winner = next(r.json() for r in responses if r.status_code == 200)
        self.assertEqual(await self.status_v2(**self.versioned), winner)
        self.assertEqual((await self.client.post(PATH + "/clock", headers=self.versioned, json={})).status_code, 422)
        self.assertEqual((await self.change(winner, "10:00-19:00", expected_revision="bad")).status_code, 422)
        self.assertEqual((await self.change(winner, "10:00-19:00", enabled=True)).status_code, 422)
        legacy = await self.client.post(PATH + "/clock", headers=self.headers, json={})
        self.assertEqual(legacy.status_code, 200)
        self.assertEqual(legacy.json(), {k: v for k, v in issued.items() if not k.startswith("clock_")})
        self.assertEqual((await self.change(winner, "10:00-19:00")).status_code, 409)
        self.model.assert_not_awaited()
