from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from flask import Flask, abort, request
from itsdangerous import TimestampSigner

from bot_console.alias_auth import install_alias_auth


CANONICAL = "https://node.example.ts.net:8443"
ALIAS = "https://bot-console.example"
HOST = urlsplit(ALIAS).hostname
OPERATOR = "operator@example.test"
STATE_COOKIE = "__Host-bot-console-state"
SESSION_COOKIE = "__Host-bot-console-session"


class AliasAuthenticationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.state = Path(directory.name)
        self.key = self.state / "alias-signing.key"
        self.key.write_bytes(b"s" * 32)
        self.key.chmod(0o600)
        self.alias = self.app("alias")
        self.canonical = self.app("canonical")
        self.browser = self.alias.test_client()

    def app(self, ingress, *, operator=OPERATOR):
        app = Flask(__name__, static_folder=None)
        auth = install_alias_auth(
            app, ingress=ingress, canonical_origin=CANONICAL, alias_origin=ALIAS,
            state_dir=self.state, operator=operator,
        )

        @app.before_request
        def auth_gate():
            if ingress == "canonical" and request.headers.get("Tailscale-User-Login") != operator:
                abort(403)
            if ingress == "alias" and request.method == "POST" and (
                request.headers.get("Origin") != ALIAS or request.headers.get("X-Bot-Console") != "1"
            ):
                abort(403)
            if ingress == "alias" and request.path in ("/", "/sign-in/sign-out") and not auth.authenticated():
                abort(403)

        @app.get("/")
        def index():
            return "OK"

        return app

    def start(self, browser=None):
        browser = browser or self.browser
        response = browser.get("/sign-in", base_url=ALIAS)
        self.assertIn(response.status_code, (302, 303))
        target = urlsplit(response.headers["Location"])
        self.assertEqual(f"{target.scheme}://{target.netloc}", CANONICAL)
        self.assertEqual(target.path, "/sign-in/authorize")
        self.assertRegex(parse_qs(target.query)["state"][0], r"^[a-f0-9]{64}$")
        return response

    def ticket(self, start, *, app=None, operator=OPERATOR):
        response = (app or self.canonical).test_client().get(
            start.headers["Location"], headers={"Tailscale-User-Login": operator},
        )
        self.assertEqual(response.status_code, 303)
        target = urlsplit(response.headers["Location"])
        self.assertEqual(f"{target.scheme}://{target.netloc}{target.path}", ALIAS + "/sign-in/finish")
        self.assertFalse(target.query)
        return parse_qs(target.fragment)["ticket"][0]

    def redeem(self, ticket, browser=None):
        return (browser or self.browser).post(
            "/sign-in/finish", json={"ticket": ticket}, base_url=ALIAS,
            headers={"Origin": ALIAS, "X-Bot-Console": "1"},
        )

    def test_browser_signs_in_through_the_operator_path_using_host_only_cookies(self):
        self.assertEqual(self.browser.get("/", base_url=ALIAS).status_code, 403)
        started = self.start()
        state_cookie = started.headers.getlist("Set-Cookie")[0]
        for flag in ("Secure", "HttpOnly", "Path=/", "Max-Age=300"):
            self.assertIn(flag, state_cookie)
        self.assertNotIn("Domain=", state_cookie)
        self.assertEqual(self.canonical.test_client().get(started.headers["Location"]).status_code, 403)
        page = self.browser.get("/sign-in/finish", base_url=ALIAS)
        self.assertIn(b'src="/sign-in/finish.js"', page.data)
        page.close()
        script = self.browser.get("/sign-in/finish.js", base_url=ALIAS)
        self.assertIn(b"window.history.replaceState", script.data)
        script.close()
        result = self.redeem(self.ticket(started))
        self.assertEqual(result.status_code, 200)
        auth_cookie = next(v for v in result.headers.getlist("Set-Cookie") if v.startswith(SESSION_COOKIE))
        for flag in ("Secure", "HttpOnly", "Path=/", "Max-Age=28800"):
            self.assertIn(flag, auth_cookie)
        self.assertNotIn("Domain=", auth_cookie)
        self.assertTrue(any("SameSite=" in v for v in result.headers.getlist("Set-Cookie")))
        self.assertIsNone(self.browser.get_cookie(STATE_COOKIE, domain=HOST))
        self.assertEqual(self.browser.get("/", base_url=ALIAS).status_code, 200)
        self.assertEqual(self.browser.get("/sign-in/authorize", base_url=ALIAS).status_code, 404)

    def test_a_new_browser_or_new_state_cannot_use_the_ticket(self):
        started = self.start()
        ticket = self.ticket(started)
        other = self.alias.test_client()
        self.assertEqual(self.redeem(ticket, other).status_code, 403)
        self.start(other)
        self.assertEqual(self.redeem(ticket, other).status_code, 403)
        self.assertEqual(self.redeem(ticket).status_code, 200)

    def test_concurrent_redemption_with_the_same_state_can_only_succeed_once(self):
        started = self.start()
        cookie = self.browser.get_cookie(STATE_COOKIE, domain=HOST)
        ticket = self.ticket(started)

        def redeem_duplicate(_):
            other = self.alias.test_client()
            other.set_cookie(STATE_COOKIE, cookie.value, domain=HOST)
            return self.redeem(ticket, other).status_code

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(redeem_duplicate, range(2))), [200, 403])

    def test_ticket_and_session_expire(self):
        with patch.object(TimestampSigner, "get_timestamp", return_value=1000):
            ticket = self.ticket(self.start())
        with patch.object(TimestampSigner, "get_timestamp", return_value=1121):
            self.assertEqual(self.redeem(ticket).status_code, 403)
            self.assertEqual(self.redeem(self.ticket(self.start())).status_code, 200)
        with patch.object(TimestampSigner, "get_timestamp", return_value=1121 + 28801):
            self.assertEqual(self.browser.get("/", base_url=ALIAS).status_code, 403)

    def test_ticket_cannot_outlive_the_browser_state(self):
        with patch.object(TimestampSigner, "get_timestamp", return_value=1000):
            started = self.start()
        with patch.object(TimestampSigner, "get_timestamp", return_value=1301):
            self.assertEqual(self.redeem(self.ticket(started)).status_code, 403)

    def test_ticket_is_bound_to_current_operator_and_sign_out_clears_cookie(self):
        started = self.start()
        other_operator = "another@example.test"
        other = self.app("canonical", operator=other_operator)
        self.assertEqual(self.redeem(self.ticket(started, app=other, operator=other_operator)).status_code, 403)
        self.assertEqual(self.redeem(self.ticket(started)).status_code, 200)
        response = self.browser.post(
            "/sign-in/sign-out", base_url=ALIAS,
            headers={"Origin": ALIAS, "X-Bot-Console": "1"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"ok": True})
        self.assertIsNone(self.browser.get_cookie(SESSION_COOKIE, domain=HOST))
        self.assertEqual(self.browser.get("/", base_url=ALIAS).status_code, 403)
        landing = self.browser.get("/sign-in/signed-out", base_url=ALIAS)
        self.assertIn(b'href="/sign-in"', landing.data)
        landing.close()

    def test_a_permissive_signing_key_is_rejected(self):
        self.key.chmod(0o644)
        with self.assertRaises(PermissionError):
            self.app("alias")
