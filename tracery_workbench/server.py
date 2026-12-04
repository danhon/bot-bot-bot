"""Serve the offline workbench for explicitly configured grammar files."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv4Address, IPv4Network
import json
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs, urlsplit

from .compiler import GenerationError, load_config, load_grammar, read_json5
from .engine import REPORT_DRAWS, REPORT_SEED, Workbench


ASSETS = Path(__file__).with_name("assets")


def projects(config):
    return {name: Workbench(load_config(config, name), title=name.replace("-", " ").title())
            for name in read_json5(config)}


def handler_for(workbenches, default, samples):
    assets = {
        "/": ("text/html; charset=utf-8", "index.html"),
        "/workbench.css": ("text/css; charset=utf-8", "workbench.css"),
        "/workbench.js": ("text/javascript; charset=utf-8", "workbench.js"),
        "/headline/": ("text/html; charset=utf-8", "headline.html"),
        "/headline.css": ("text/css; charset=utf-8", "headline.css"),
        "/headline.js": ("text/javascript; charset=utf-8", "headline.js"),
    }
    assets = {route: (media, (ASSETS / filename).read_bytes()) for route, (media, filename) in assets.items()}
    choices = {name: item.title for name, item in workbenches.items()}
    documents = {}
    document_lock = Lock()

    def grammar_document(project, workbench):
        with document_lock:
            if project not in documents:
                policy = workbench.policy
                documents[project] = {
                    "project": project, "default_project": default, "projects": choices,
                    "title": workbench.title, "threaded": workbench.threaded,
                    "presentation": workbench.presentation,
                    "policy": {"limit": policy.limit, "unit": policy.unit,
                               "target": policy.target, "reply": bool(policy.reply)},
                    "revision": workbench.revision, "default_format": workbench.default_format,
                    "formats": {name: format.title for name, format in workbench.formats.items()},
                    "source": workbench.source, "lint": workbench.lint(),
                    "report": workbench.report(REPORT_SEED, samples),
                }
            return documents[project]

    class Handler(BaseHTTPRequestHandler):
        def send_content(self, status, media, body):
            self.send_response(status)
            self.send_header("Content-Type", media)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; object-src 'none'; base-uri 'none'; "
                             "form-action 'none'; frame-ancestors 'none'; style-src 'self' 'unsafe-inline'")
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, data, status=200):
            self.send_content(status, "application/json; charset=utf-8",
                              json.dumps(data, ensure_ascii=False).encode("utf-8"))

        def do_GET(self):
            request = urlsplit(self.path)
            if request.path in assets:
                self.send_content(200, *assets[request.path])
                return
            if request.path not in {"/api/grammar", "/api/draft"}:
                self.send_json({"error": "Page not found."}, 404)
                return
            try:
                query = parse_qs(request.query, max_num_fields=6)
            except ValueError:
                self.send_json({"error": "Invalid query parameters."}, 400)
                return
            project = query.get("project", [default])[0]
            workbench = workbenches.get(project)
            if workbench is None:
                self.send_json({"error": "Choose a configured grammar."}, 400)
                return
            if request.path == "/api/grammar":
                self.send_json(grammar_document(project, workbench))
                return
            try:
                seed = int(query.get("seed", [str(REPORT_SEED)])[0])
                format_id = query.get("format", ["auto"])[0]
                fit = query.get("fit", ["0"])[0]
                if not 0 <= seed < 2**32 or format_id not in {"auto", *workbench.formats} or fit not in {"0", "1"}:
                    raise ValueError
            except ValueError:
                self.send_json({"error": "Choose a known format and a seed from 0 to 4294967295."}, 400)
                return
            try:
                self.send_json(workbench.draft(seed, format_id, fit == "1"))
            except GenerationError as error:
                self.send_json({"error": str(error)}, 422)

    return Handler


def main(*, default_config=None, build_projects=projects, build_standalone=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="127.0.0.1", type=IPv4Address)
    parser.add_argument("--port", default=38480, type=int)
    source = parser.add_mutually_exclusive_group(required=default_config is None)
    source.add_argument("--config", type=Path, help="JSON5 project manifest")
    source.add_argument("--grammar", type=Path, help="A standalone JSON5 grammar file")
    parser.add_argument("--project", help="Default project from the manifest")
    parser.add_argument("--threaded", action="store_true", help="Split a standalone grammar's drafts by line")
    parser.add_argument("--samples", type=int, default=REPORT_DRAWS)
    args = parser.parse_args()
    if not (args.bind.is_loopback or args.bind in IPv4Network("100.64.0.0/10")):
        parser.error("Bind to localhost or a Tailscale IPv4 address.")
    if not 1 <= args.samples <= 50_000:
        parser.error("Choose 1–50,000 samples.")
    if args.threaded and args.grammar is None:
        parser.error("--threaded only applies to --grammar. Use threaded in the manifest for --config.")
    try:
        if args.grammar is not None:
            if build_standalone is None:
                compiled = load_grammar(args.grammar, threaded=args.threaded)
                workbenches = {"grammar": Workbench(compiled, title=args.grammar.stem)}
            else:
                workbenches = build_standalone(args.grammar, args.threaded)
        else:
            workbenches = build_projects(args.config or default_config)
    except GenerationError as error:
        parser.error(str(error))
    default = args.project or next(iter(workbenches), None)
    if default not in workbenches:
        parser.error("Choose a configured project.")
    with ThreadingHTTPServer((str(args.bind), args.port), handler_for(workbenches, default, args.samples)) as server:
        print(f"Tracery workbench on http://{args.bind}:{server.server_port}", flush=True)
        server.serve_forever()
