from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
from socketserver import UnixStreamServer
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

import httpx

from starfleet_claims import AppView, LabelerSocket
from test_starfleet_claims import AUTHOR, BOT, HANDLE, event, post_uri, thread_for
from utils.claims import AssignmentConflict


class ClaimsTransportTests(unittest.TestCase):
    def test_appview_read_uses_the_verified_session_and_threadgate_projection(self):
        uri = post_uri(AUTHOR, "post-1")
        status = {"thread": {"$type": "app.bsky.feed.defs#notFoundPost", "uri": uri}}

        def handle(request):
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.url.path, "/xrpc/app.bsky.feed.getPostThread")
            self.assertEqual(request.url.params["uri"], uri)
            self.assertEqual(request.url.params["parentHeight"], "0")
            self.assertEqual(request.url.params["depth"], "1")
            self.assertEqual(request.headers["authorization"], "Bearer fixture-access")
            self.assertEqual(request.headers["atproto-proxy"], "did:web:api.bsky.app#bsky_appview")
            return httpx.Response(200, json=status)

        with httpx.Client(transport=httpx.MockTransport(handle)) as client:
            read = AppView(client, "https://pds.example.com", lambda: "fixture-access")
            self.assertEqual(read(uri, depth=1), status)

    def test_appview_not_found_is_distinct_from_an_unavailable_service(self):
        uri = post_uri(AUTHOR, "post-1")
        replies = iter([httpx.Response(400, json={"error": "NotFound"}), httpx.Response(503)])
        with httpx.Client(transport=httpx.MockTransport(lambda _: next(replies))) as client:
            read = AppView(client, "https://pds.example.com", lambda: "fixture-access")
            result = read(uri, depth=0)
            self.assertEqual(result["thread"]["$type"], "app.bsky.feed.defs#notFoundPost")
            with self.assertRaises(OSError):
                read(uri, depth=0)

    def test_real_unix_socket_receives_private_assignment_and_removal(self):
        received = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_PUT(self):
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                received.append((self.path, request))
                if "expected" in request and request["value"] == "sf-ens-other-job":
                    status = 409
                    result = {"error": "LabelChanged", "value": "sf-ens-artifact-curator"}
                elif request["value"] == "sf-ens-unavailable":
                    status = 404
                    result = {"error": "NotFound"}
                else:
                    status = 200
                    result = {"changed": True, "value": request["value"]}
                body = json.dumps(result).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "assignment.sock"
            with UnixStreamServer(str(path), Handler) as server:
                path.chmod(0o600)
                worker = Thread(target=server.serve_forever, daemon=True)
                worker.start()
                try:
                    with LabelerSocket(path) as assign:
                        assign(AUTHOR, "sf-ens-artifact-curator")
                        assign(AUTHOR, None)
                        assign(AUTHOR, "sf-posting-tranquility-base", slot="posting")
                        assign(AUTHOR, None, slot="posting")
                        assign(AUTHOR, "sf-ens-artifact-curator", expected=None)
                        with self.assertRaisesRegex(AssignmentConflict, "sf-ens-artifact-curator"):
                            assign(AUTHOR, "sf-ens-other-job", expected=None)
                        with self.assertRaises(OSError):
                            assign(AUTHOR, "sf-ens-unavailable", expected=None)
                finally:
                    server.shutdown()
                    worker.join(timeout=5)
        self.assertEqual(received, [
            ("/assignment", {"did": AUTHOR, "value": "sf-ens-artifact-curator"}),
            ("/assignment", {"did": AUTHOR, "value": None}),
            ("/assignment/posting", {"did": AUTHOR, "value": "sf-posting-tranquility-base"}),
            ("/assignment/posting", {"did": AUTHOR, "value": None}),
            ("/assignment/conditional", {"did": AUTHOR, "value": "sf-ens-artifact-curator", "expected": None}),
            ("/assignment/conditional", {"did": AUTHOR, "value": "sf-ens-other-job", "expected": None}),
            ("/assignment/conditional", {"did": AUTHOR, "value": "sf-ens-unavailable", "expected": None}),
        ])

    def test_cli_dry_run_uses_only_a_local_fixture_and_deduplicates(self):
        from datetime import UTC, datetime
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            frame = event(1, f"{HANDLE} claim sf-ens-artifact-curator", at=datetime.now(UTC))
            fixture = root / "fixture.json"
            fixture.write_text(json.dumps({
                "events": [frame, frame], "threads": {post_uri(AUTHOR, "post-1"): thread_for(frame)},
            }))
            policy = root / "policy.json"
            policy.write_text(
                '{"labelValues":["sf-ens-artifact-curator"],"labelValueDefinitions":'
                '[{"identifier":"sf-ens-artifact-curator","locales":[{"lang":"en","name":"Artifact Curator"}]}]}'
            )
            result = subprocess.run([
                sys.executable, "starfleet_claims.py", "--bot-did", BOT, "--allow-did", AUTHOR,
                "dry-run", "--policy", str(policy), str(fixture),
            ], capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        actions = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(actions[0], {"action": "assignment", "did": AUTHOR, "value": "sf-ens-artifact-curator"})
        self.assertEqual(len(actions), 2)
        self.assertIn("Artifact Curator", actions[1]["text"])
        self.assertNotIn("#", actions[1]["text"])


    def test_cli_dry_run_uses_posting_codes_in_the_combined_policy(self):
        from datetime import UTC, datetime
        job = "sf-ens-artifact-curator"
        posting = "sf-posting-tranquility-base"
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            frame = event(1, f"{HANDLE} posting {posting}", at=datetime.now(UTC))
            fixture = root / "fixture.json"
            fixture.write_text(json.dumps({
                "events": [frame], "threads": {post_uri(AUTHOR, "post-1"): thread_for(frame)},
            }))
            policy = root / "policy.json"
            definitions = [
                {"identifier": job, "locales": [{"lang": "en", "name": "Artifact Curator"}]},
                {"identifier": posting, "locales": [{"lang": "en", "name": "Posting · Tranquility Base"}]},
            ]
            policy.write_text(json.dumps({"labelValues": [job, posting], "labelValueDefinitions": definitions}))
            result = subprocess.run([
                sys.executable, "starfleet_claims.py", "--bot-did", BOT, "--allow-did", AUTHOR,
                "dry-run", "--policy", str(policy), str(fixture),
            ], capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        actions = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(actions[0], {"action": "assignment", "did": AUTHOR, "value": posting, "slot": "posting"})
        self.assertEqual(len(actions), 2)
        self.assertIn("Posting · Tranquility Base", actions[1]["text"])


if __name__ == "__main__":
    unittest.main()
