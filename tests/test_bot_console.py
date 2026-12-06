from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock
from uuid import uuid4

from PIL import Image

from bot_console.app import create_app
from bot_console.bluesky import ConsoleError


ORIGIN = "https://console.example"
BACKEND = "http://localhost"
OPERATOR = {
    "Tailscale-User-Login": "operator@example.test",
    "X-Forwarded-Host": "console.example",
    "X-Forwarded-Proto": "https",
}
WRITE = {**OPERATOR, "Origin": ORIGIN, "X-Bot-Console": "1"}
POST_URI = "at://did:plc:crew/app.bsky.feed.post/abc"


class ConsoleTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = self.root / "accounts.json"
        self.accounts = {
            name: {
                "handle": f"{name}.bsky.social",
                "did": f"did:plc:{name}",
                "app_password": "console-fixture-password",
                "pds": "https://bsky.social",
            }
            for name in ("jobs", "designs")
        }
        self.config.write_text(json.dumps(self.accounts))
        self.config.chmod(0o600)
        self.provider = Mock()
        self.history = Mock()
        self.provider.connect.side_effect = lambda _, account: {
            "handle": account.handle, "did": account.did, "name": "", "avatar": "",
        }
        self.provider.send.return_value = {
            "uri": "at://did:plc:jobs/app.bsky.feed.post/posted",
            "url": "https://bsky.app/profile/jobs.bsky.social/post/posted",
        }
        self.client = self.app().test_client()

    def app(self):
        return create_app(operator="operator@example.test", origin=ORIGIN, state_dir=self.root / "state",
                          account_file=self.config, provider=self.provider, history=self.history)

    def test_history_requires_operator_and_selected_did_but_not_a_bluesky_session(self):
        path = "/api/accounts/jobs/history?did=did:plc:jobs&kind=like&cursor=next_page"
        self.assertEqual(self.client.get(path, base_url=BACKEND).status_code, 403)
        wrong = path.replace("did:plc:jobs", "did:plc:designs")
        self.assertEqual(self.client.get(wrong, headers=OPERATOR, base_url=BACKEND).status_code, 409)
        self.history.page.assert_not_called()
        self.history.page.return_value = {"enrolled": True, "events": [], "nextCursor": None}
        response = self.client.get(path, headers=OPERATOR, base_url=BACKEND)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, self.history.page.return_value)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.history.page.assert_called_once_with("did:plc:jobs", "like", "next_page")
        self.provider.connect.assert_not_called()

    def connect(self, name):
        response = self.connection(name, "connect")
        self.assertEqual(response.status_code, 200)
        return response.json["account"]["generation"]

    def connection(self, name, action, *, did=None, generation=None):
        accounts = self.client.get("/api/accounts", base_url=BACKEND, headers=OPERATOR).json["accounts"]
        current = next(account for account in accounts if account["id"] == name)
        return self.client.post(f"/api/accounts/{name}/{action}", headers=WRITE, json={
            "did": did or current["did"], "generation": current["generation"] if generation is None else generation,
        }, base_url=BACKEND)

    def send(self, payload, name="jobs"):
        return self.client.post(f"/api/accounts/{name}/send", headers=WRITE, json=payload, base_url=BACKEND)

    def draft(self, generation, **changes):
        return {
            "requestId": str(uuid4()), "generation": generation, "text": "Fictional announcement",
            "did": "did:plc:jobs", "replyTo": POST_URI, "images": [], **changes,
        }

    def test_operator_and_same_origin_are_required(self):
        self.assertEqual(self.client.get("/api/accounts", base_url=BACKEND).status_code, 403)
        self.assertEqual(self.client.get("/api/accounts", base_url=BACKEND, headers={
            **OPERATOR, "X-Forwarded-Host": "other.example",
        }).status_code, 403)
        self.assertEqual(self.client.get("/api/accounts", base_url=BACKEND, headers={
            **OPERATOR, "X-Forwarded-Proto": "http",
        }).status_code, 403)
        self.assertEqual(self.client.post("/api/accounts/jobs/connect", base_url=BACKEND, headers={
            **WRITE, "Origin": "https://other.example",
        }, json={}).status_code, 403)
        self.provider.connect.assert_not_called()
        self.assertEqual(self.client.get("/api/accounts", base_url=BACKEND, headers=OPERATOR)
                         .headers["Referrer-Policy"], "same-origin")

    def test_experiments_ingress_requires_its_own_browser_session(self):
        state = self.root / "state"
        state.mkdir(mode=0o700)
        key = state / "alias-signing.key"
        key.write_bytes(b"a" * 32)
        key.chmod(0o600)
        alias = "https://alias.example"
        client = create_app(operator="operator@example.test", origin=ORIGIN, alias_origin=alias,
                            ingress="alias", state_dir=state, account_file=self.config,
                            provider=self.provider).test_client()
        page = client.get("/", base_url=alias, headers={"X-Forwarded-Proto": "https"})
        self.assertEqual(page.status_code, 303)
        self.assertEqual(page.headers["Location"], "/sign-in")
        spoof = client.get("/api/accounts", base_url=alias, headers={
            **OPERATOR, "X-Forwarded-Host": "alias.example",
        })
        self.assertEqual(spoof.status_code, 403)
        self.assertEqual(client.post("/sign-in/finish", base_url=alias, headers={
            "X-Forwarded-Proto": "https", "X-Bot-Console": "1", "Origin": ORIGIN,
        }, json={}).status_code, 403)

    def test_account_sessions_survive_restart_and_disconnect_is_independent(self):
        self.connect("jobs")
        generation = self.connect("designs")
        self.client = self.app().test_client()
        response = self.connection("jobs", "disconnect")
        self.assertEqual(response.json["account"]["status"], "disconnected")
        self.provider.disconnect.assert_called_once()
        accounts = self.client.get("/api/accounts", base_url=BACKEND, headers=OPERATOR).json["accounts"]
        designs = next(account for account in accounts if account["id"] == "designs")
        self.assertEqual((designs["status"], designs["generation"]), ("connected", generation))
        self.assertNotIn("app_password", designs)

    def test_stale_tab_cannot_disconnect_a_replaced_session(self):
        old = self.connect("jobs")
        self.connect("jobs")
        self.assertEqual(self.connection("jobs", "disconnect", generation=old).status_code, 409)
        self.provider.disconnect.assert_not_called()
        self.assertEqual(self.connection("jobs", "disconnect", did="did:plc:wrong").status_code, 409)
        self.provider.disconnect.assert_not_called()

    def test_activity_requires_the_displayed_did_and_generation(self):
        original = self.connect("jobs")
        current = self.connect("jobs")
        self.provider.posts.return_value = []
        for did, generation in (("did:plc:jobs", original), ("did:plc:other", current)):
            response = self.client.get("/api/accounts/jobs/posts", base_url=BACKEND, headers=OPERATOR,
                                       query_string={"did": did, "generation": generation})
            self.assertEqual(response.status_code, 409)
        self.provider.posts.assert_not_called()
        response = self.client.get("/api/accounts/jobs/posts", base_url=BACKEND, headers=OPERATOR,
                                   query_string={"did": "did:plc:jobs", "generation": current})
        self.assertEqual(response.json, {"posts": []})

    def test_generation_and_request_id_bind_the_sender_and_reply(self):
        old = self.connect("jobs")
        new = self.connect("jobs")
        self.connect("designs")
        self.assertEqual(self.send(self.draft(old)).status_code, 409)
        payload = self.draft(new)
        receipt = self.send(payload)
        self.assertEqual(receipt.status_code, 200)
        self.assertEqual(receipt.json["account"], "jobs.bsky.social")
        self.assertEqual(self.send(payload).json, receipt.json)
        self.assertEqual(self.send({**payload, "generation": 1}, "designs").status_code, 409)
        self.assertEqual(self.send({**payload, "requestId": str(uuid4()), "generation": 1}, "designs").status_code, 409)
        self.provider.send.assert_called_once()
        self.assertEqual(self.provider.send.call_args.args[3], POST_URI)

    def test_old_receipt_cannot_confirm_a_reassigned_account(self):
        payload = self.draft(self.connect("jobs"))
        self.assertEqual(self.send(payload).status_code, 200)
        self.accounts["jobs"]["did"] = "did:plc:replacement"
        self.config.write_text(json.dumps(self.accounts))
        generation = self.connect("jobs")
        response = self.send({**payload, "generation": generation, "did": "did:plc:replacement"})
        self.assertEqual(response.status_code, 409)
        self.provider.send.assert_called_once()

    def test_credentials_rotated_since_composing_require_reconnection(self):
        generation = self.connect("jobs")
        self.accounts["jobs"]["app_password"] = "different-console-credential"
        self.config.write_text(json.dumps(self.accounts))
        self.assertEqual(self.send(self.draft(generation)).status_code, 409)
        self.provider.send.assert_not_called()

    def test_per_image_alt_text_validation_and_order(self):
        generation = self.connect("jobs")
        image = io.BytesIO()
        Image.new("RGB", (2, 3)).save(image, format="PNG")
        data = b64encode(image.getvalue()).decode()
        self.assertEqual(self.send(self.draft(generation, images=[{"data": data, "alt": ""}])).status_code, 400)
        self.provider.send.assert_not_called()
        images = [{"data": data, "alt": alt} for alt in ("First card", "Second card")]
        self.assertEqual(self.send(self.draft(generation, images=images)).status_code, 200)
        uploads = self.provider.send.call_args.args[4]
        self.assertEqual([upload[1:] for upload in uploads], [
            ("image/png", "First card", 2, 3), ("image/png", "Second card", 2, 3),
        ])

    def test_ambiguous_send_cannot_be_replayed_after_restart(self):
        generation = self.connect("jobs")
        payload = self.draft(generation)
        self.provider.send.side_effect = ConsoleError(502, "ambiguous", "Check recent posts.", uncertain=True)
        self.assertEqual(self.send(payload).json["error"], "ambiguous")
        self.client = self.app().test_client()
        self.assertEqual(self.send(payload).json["error"], "ambiguous")
        self.provider.send.assert_called_once()

    def test_resolving_an_unseen_request_cancels_its_delayed_send(self):
        payload = self.draft(self.connect("jobs"))
        resolved = self.client.post("/api/accounts/jobs/resolve-send", headers=WRITE, base_url=BACKEND,
                                    json={k: payload[k] for k in ("did", "requestId")})
        self.assertEqual(resolved.json, {"state": "cancelled"})
        self.assertEqual(self.send(payload).status_code, 409)
        self.provider.send.assert_not_called()

    def test_resolve_returns_the_confirmed_receipt(self):
        payload = self.draft(self.connect("jobs"))
        receipt = self.send(payload).json
        resolved = self.client.post("/api/accounts/jobs/resolve-send", headers=WRITE, base_url=BACKEND,
                                    json={k: payload[k] for k in ("did", "requestId")})
        self.assertEqual(resolved.json, {"state": "confirmed", "receipt": receipt})

    def test_shared_unresolved_send_blocks_new_requests_until_acknowledged(self):
        generation = self.connect("jobs")
        original = self.draft(generation)
        self.provider.send.side_effect = ConsoleError(502, "ambiguous", "Check recent posts.", uncertain=True)
        self.assertEqual(self.send(original).json["error"], "ambiguous")
        accounts = self.client.get("/api/accounts", base_url=BACKEND, headers=OPERATOR).json["accounts"]
        self.assertEqual(next(a for a in accounts if a["id"] == "jobs")["pendingSends"], [original["requestId"]])
        another = self.draft(generation)
        self.assertEqual(self.send(another).json["pendingSends"], [original["requestId"]])
        self.provider.send.assert_called_once()
        resolved = self.client.post("/api/accounts/jobs/resolve-send", headers=WRITE, base_url=BACKEND,
                                    json={k: original[k] for k in ("did", "requestId")})
        self.assertEqual(resolved.json, {"state": "unknown"})
        self.assertEqual(self.send(original).json["error"], "ambiguous")
        self.provider.send.side_effect = None
        self.assertEqual(self.send(another).status_code, 200)

    def test_resolve_waits_for_an_inflight_send(self):
        payload = self.draft(self.connect("jobs"))
        sending, finish, resolving = Event(), Event(), Event()
        receipt = self.provider.send.return_value

        def slow_send(*args):
            sending.set()
            self.assertTrue(finish.wait(5))
            return receipt

        def resolve():
            resolving.set()
            with self.app().test_client() as other_tab:
                return other_tab.post("/api/accounts/jobs-renamed/resolve-send", headers=WRITE, base_url=BACKEND,
                                      json={k: payload[k] for k in ("did", "requestId")}).json

        self.provider.send.side_effect = slow_send
        with ThreadPoolExecutor(2) as requests:
            pending = requests.submit(self.send, payload)
            try:
                self.assertTrue(sending.wait(5))
                self.accounts["jobs-renamed"] = self.accounts.pop("jobs")
                self.config.write_text(json.dumps(self.accounts))
                reconciliation = requests.submit(resolve)
                self.assertTrue(resolving.wait(5))
                with self.assertRaises(TimeoutError):
                    reconciliation.result(0.1)
            finally:
                finish.set()
            self.assertEqual(reconciliation.result(5), {"state": "confirmed", "receipt": pending.result(5).json})
