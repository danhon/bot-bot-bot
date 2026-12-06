"""Dan's private Bluesky test console."""

from base64 import b64decode
import binascii
from contextlib import contextmanager
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import stat
from urllib.parse import urlsplit
from uuid import UUID

from atproto_post.text import graphemes
from flask import Flask, jsonify, redirect, request, send_from_directory
from PIL import Image, UnidentifiedImageError
from werkzeug.exceptions import HTTPException

from bot_console.bluesky import Bluesky, ConsoleError
from bot_console.sonde import SondeHistory
from bot_console.store import Store
from utils.bluesky import Account, fits_post


KEY = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
DID = r"did:[a-z]+:[A-Za-z0-9.:%_-]+"
POST = re.compile(rf"at://{DID}/app\.bsky\.feed\.post/[A-Za-z0-9._~:-]{{1,512}}")
MIMES = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}
STATIC = Path(__file__).with_name("static")
AMBIGUOUS = "Bluesky may have accepted this send. Check the selected account’s recent posts."


def read_accounts(path):
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return {}
    if not stat.S_ISREG(mode) or stat.S_IMODE(mode) != 0o600 or path.stat().st_size > 65_536:
        raise PermissionError("Console account config requires a mode-600 file")
    raw = json.loads(path.read_text(encoding="utf-8"))
    accounts = {}
    seen = set()
    for key, item in raw.items():
        account = Account(item["handle"], item.get("app_password", ""), item.get("pds", "https://bsky.social"), item["did"])
        pds = urlsplit(account.pds)
        if (not KEY.fullmatch(key) or not re.fullmatch(r"[a-zA-Z0-9.-]{3,253}", account.handle)
                or not re.fullmatch(DID, account.did) or account.did in seen
                or not isinstance(account.app_password, str) or pds.scheme != "https" or not pds.hostname
                or pds.username or pds.password or pds.path.rstrip("/") or pds.query or pds.fragment):
            raise ValueError("Invalid console account configuration")
        seen.add(account.did)
        accounts[key] = account
    return accounts


def fingerprint(account):
    fields = [account.did, account.handle, account.pds, account.app_password]
    return sha256(json.dumps(fields).encode()).hexdigest()


def account_view(key, account, saved, pending=()):
    state = saved["status"] if saved else "disconnected"
    if state == "connected" and saved["fingerprint"] != fingerprint(account):
        state = "expired"
    identity = json.loads(saved["identity"]) if saved and saved["fingerprint"] == fingerprint(account) else {}
    return {
        "id": key, "did": account.did, "handle": account.handle, "name": identity.get("name", ""),
        "avatar": identity.get("avatar", ""), "status": state, "available": bool(account.app_password),
        "generation": saved["generation"] if saved else 0,
        "pendingSends": list(pending),
    }


def invalid(message):
    return ConsoleError(400, "invalid", message)


def valid_request_id(value):
    try:
        request_uuid = UUID(value)
        if request_uuid.version == 4 and str(request_uuid) == value:
            return value
    except (AttributeError, TypeError, ValueError):
        pass
    raise invalid("Invalid request ID.")


def decode_images(items):
    if not isinstance(items, list) or len(items) > 4:
        raise invalid("Attach up to four images.")
    images = []
    for item in items:
        if not isinstance(item, dict):
            raise invalid("Each image needs content and a description.")
        alt, data = item.get("alt"), item.get("data")
        if (not isinstance(alt, str) or not alt.strip() or graphemes(alt) > 1000
                or len(alt.encode()) > 10_000):
            raise invalid("Enter an alt description of up to 1,000 characters for each image.")
        if not isinstance(data, str) or len(data) > 1_333_336:
            raise invalid("Each image must be at most 1 MB.")
        try:
            content = b64decode(data, validate=True)
        except (ValueError, binascii.Error):
            raise invalid("An image could not be read.") from None
        if not content or len(content) > 1_000_000:
            raise invalid("Each image must be at most 1 MB.")
        try:
            with Image.open(io.BytesIO(content)) as image:
                mime = MIMES.get(image.format)
                width, height = image.size
                if not mime or width * height > 24_000_000 or getattr(image, "is_animated", False):
                    raise invalid("Use a still JPEG, PNG, or WebP image up to 24 megapixels.")
                image.verify()
        except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError):
            raise invalid("An image could not be read.") from None
        images.append((content, mime, alt.strip(), width, height))
    return images


def create_app(*, operator=None, origin=None, alias_origin=None, ingress=None,
               state_dir=None, account_file=None, provider=None, history=None):
    app = Flask(__name__, static_folder=None)
    app.config.update(MAX_CONTENT_LENGTH=5_500_000)
    operator = operator or os.getenv("BOT_CONSOLE_OPERATOR", "")
    origin = origin or os.getenv("BOT_CONSOLE_ORIGIN", "")
    origin_host = urlsplit(origin).netloc.lower()
    alias_origin = alias_origin or os.getenv("BOT_CONSOLE_ALIAS_ORIGIN", "")
    ingress = ingress or os.getenv("BOT_CONSOLE_INGRESS", "canonical")
    alias_host = urlsplit(alias_origin).netloc.lower()
    state_dir = Path(state_dir or os.getenv("BOT_CONSOLE_STATE", "/state"))
    account_file = Path(account_file or os.getenv("BOT_CONSOLE_CONFIG", "/config/accounts.json"))
    provider = provider if provider is not None else Bluesky(state_dir)
    history = history if history is not None else SondeHistory(account_file.with_name("sonde-history.json"))
    store = Store(state_dir)

    if ingress not in {"canonical", "alias"} or (ingress == "alias" and not alias_host):
        raise ValueError("Invalid console ingress configuration")
    alias_auth = None
    if alias_origin:
        from bot_console.alias_auth import install_alias_auth
        from bot_console.check_deploy import https_origin

        if not https_origin(alias_origin) or not https_origin(origin) or alias_host == origin_host:
            raise ValueError("Invalid console sign-in origins")
        alias_auth = install_alias_auth(app, ingress=ingress, canonical_origin=origin,
                                       alias_origin=alias_origin, state_dir=state_dir, operator=operator)

    @app.before_request
    def gate():
        if request.path == "/healthz":
            return
        is_read = request.method in {"GET", "HEAD"}
        if request.headers.get("X-Forwarded-Proto") != "https" or not operator:
            raise ConsoleError(403, "denied", "This console is private.")
        expected_origin = alias_origin if ingress == "alias" else origin
        if not is_read and (
            request.headers.get("Origin") != expected_origin or request.headers.get("X-Bot-Console") != "1"
        ):
            raise ConsoleError(403, "denied", "Open the console directly to make changes.")
        if ingress == "alias":
            if request.host.lower() != alias_host:
                raise ConsoleError(403, "denied", "This console is private.")
            if request.path == "/sign-in/finish" or (is_read and request.path in {
                "/sign-in", "/sign-in/finish.js", "/sign-in/signed-out",
            }):
                return
            if not alias_auth.authenticated():
                if is_read and request.path == "/":
                    return redirect("/sign-in", code=303)
                raise ConsoleError(403, "console-sign-in", "Reload the console to sign in through Tailscale.")
        # Serve rewrites Host to localhost on Unix-socket backends and sets the forwarded host itself.
        elif (request.host.lower() != "localhost"
              or request.headers.get("X-Forwarded-Host", "").lower() != origin_host
              or request.headers.get("Tailscale-User-Login", "").casefold() != operator.casefold()):
            raise ConsoleError(403, "denied", "This console is private.")

    @app.after_request
    def private_headers(response):
        response.headers.update({
            "Cache-Control": "no-store",
            "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
                                       "connect-src 'self'; img-src 'self' https://cdn.bsky.app data: blob:; "
                                       "base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
            "Referrer-Policy": "same-origin",
            "X-Content-Type-Options": "nosniff",
        })
        return response

    @app.errorhandler(ConsoleError)
    def console_error(error):
        if error.uncertain:
            return jsonify(error="ambiguous", message=AMBIGUOUS), 409
        code = error.error
        if error.status == 401:
            code = "expired"
        return jsonify(error=code, message=error.message), error.status

    @app.errorhandler(HTTPException)
    def http_error(error):
        message = "The request is too large." if error.code == 413 else "This request could not be completed."
        return jsonify(error="request", message=message), error.code

    @app.errorhandler(Exception)
    def unexpected(error):
        app.logger.error("Console request failed (%s)", type(error).__name__)
        return jsonify(error="unavailable", message="The console is temporarily unavailable."), 503

    @app.get("/healthz")
    def health():
        return jsonify(status="ok", build_sha=os.getenv("BUILD_SHA", "unknown"))

    @app.get("/")
    @app.get("/<any(app.js,styles.css):asset>")
    def static(asset="index.html"):
        return send_from_directory(STATIC, asset)

    def get_account(key):
        account = read_accounts(account_file).get(key)
        if account is None:
            raise ConsoleError(404, "account-missing", "That account is no longer configured.")
        return account

    @contextmanager
    def send_account(key):
        with store.lock(key):
            account = get_account(key)
            sender = sha256(account.did.encode()).hexdigest()
            with store.lock("sender-" + sender):
                yield account

    def connected(key, account, generation=None):
        saved = store.states().get(key)
        view = account_view(key, account, saved)
        if generation is not None and (type(generation) is not int or view["generation"] != generation
                                       or view["status"] != "connected"):
            raise ConsoleError(409, "account-changed", "The account changed. Review the draft and reconnect.")
        if view["status"] != "connected":
            raise ConsoleError(401, "expired", "Connect this account to continue.")
        return json.loads(saved["identity"])

    def mark_expired(key, account, identity, error):
        if error.status == 401:
            store.set_account(key, "expired", fingerprint(account), identity)

    @app.get("/api/accounts")
    def accounts():
        saved = store.states()
        pending = store.pending()
        result = {"accounts": [account_view(key, account, saved.get(key), pending.get(account.did, ()))
                               for key, account in read_accounts(account_file).items()]}
        if ingress == "alias":
            result["browserSignOut"] = True
        return jsonify(result)

    @app.post("/api/accounts/<key>/<any(connect,disconnect):action>")
    def connection(key, action):
        if not KEY.fullmatch(key):
            raise invalid("Invalid account.")
        payload = request.get_json()
        if not isinstance(payload, dict) or type(payload.get("generation")) is not int:
            raise invalid("Refresh the selected account before changing its connection.")
        with store.lock(key):
            account = get_account(key)
            current = account_view(key, account, store.states().get(key))
            if payload.get("did") != current["did"] or payload["generation"] != current["generation"]:
                raise ConsoleError(409, "account-changed", "The account changed. Refresh the console and try again.")
            if action == "connect":
                if not account.app_password:
                    raise ConsoleError(409, "credential-missing", "Provision a dedicated console app password for this account.")
                identity = provider.connect(key, account)
                if identity.get("did") != account.did:
                    raise ConsoleError(409, "account-changed", "Bluesky returned a different account.")
                status = "connected"
            else:
                provider.disconnect(key, account)
                identity = {}
                status = "disconnected"
            store.set_account(key, status, fingerprint(account), identity)
            return jsonify(account=account_view(key, account, store.states()[key], store.pending().get(account.did, ())))

    @app.get("/api/accounts/<key>/history")
    def activity_history(key):
        if not KEY.fullmatch(key):
            raise invalid("Invalid account.")
        kind, cursor = request.args.get("kind", "all"), request.args.get("cursor")
        if kind not in {"all", "reply", "mention", "like"} or (cursor is not None and (
            not re.fullmatch(r"[A-Za-z0-9_-]{1,2048}", cursor)
        )):
            raise invalid("Choose a valid history filter or refresh the page.")
        account = get_account(key)
        if request.args.get("did") != account.did:
            raise ConsoleError(409, "account-changed", "The account changed. Refresh the console and try again.")
        return jsonify(history.page(account.did, kind, cursor))

    @app.get("/api/accounts/<key>/<any(posts,mentions,thread):view>")
    def feed(key, view):
        if not KEY.fullmatch(key):
            raise invalid("Invalid account.")
        uri = request.args.get("uri", "")
        if view == "thread" and not POST.fullmatch(uri):
            raise invalid("Choose a Bluesky post to open its thread.")
        generation = request.args.get("generation", type=int)
        if generation is None:
            raise invalid("Refresh the selected account before loading activity.")
        with store.lock(key):
            account = get_account(key)
            if request.args.get("did") != account.did:
                raise ConsoleError(409, "account-changed", "The account changed. Refresh the console and try again.")
            identity = connected(key, account, generation)
            try:
                if view == "thread":
                    return jsonify(posts=provider.thread(key, account, uri), selected=uri)
                reader = provider.posts if view == "posts" else provider.mentions
                return jsonify(posts=reader(key, account))
            except ConsoleError as error:
                mark_expired(key, account, identity, error)
                raise

    @app.post("/api/accounts/<key>/resolve-send")
    def resolve_send(key):
        if not KEY.fullmatch(key):
            raise invalid("Invalid account.")
        payload = request.get_json()
        if not isinstance(payload, dict):
            raise invalid("Invalid send acknowledgment.")
        request_id = valid_request_id(payload.get("requestId"))
        with send_account(key) as account:
            if payload.get("did") != account.did:
                raise ConsoleError(409, "account-changed", "This send belongs to a different account.")
            result = store.resolve(request_id, account.did)
            if result is None:
                raise ConsoleError(409, "account-changed", "This send belongs to a different account.")
            return jsonify(result)

    @app.post("/api/accounts/<key>/send")
    def send(key):
        if not KEY.fullmatch(key):
            raise invalid("Invalid account.")
        payload = request.get_json()
        if not isinstance(payload, dict):
            raise invalid("Invalid draft.")
        text, reply_to = payload.get("text"), payload.get("replyTo")
        request_id = valid_request_id(payload.get("requestId"))
        if not isinstance(text, str) or not fits_post(text):
            raise invalid("The post must fit within Bluesky’s 300-character limit.")
        if reply_to is not None and (not isinstance(reply_to, str) or not POST.fullmatch(reply_to)):
            raise invalid("Choose a valid post to reply to.")
        images = decode_images(payload.get("images", []))
        if not text.strip() and not images:
            raise invalid("Enter post text or attach an image.")
        digest = sha256(json.dumps([text, reply_to, payload.get("images", [])], sort_keys=True).encode()).hexdigest()
        generation = payload.get("generation")
        if type(generation) is not int:
            raise invalid("Refresh the selected account before sending.")
        with send_account(key) as account:
            if payload.get("did") != account.did:
                raise ConsoleError(409, "account-changed", "The draft was composed for a different account.")
            identity = connected(key, account, generation)
            action, receipt = store.reserve(request_id, account.did, digest)
            if action == "mismatch":
                raise ConsoleError(409, "account-changed", "This request belongs to a different draft or account.")
            if action == "unknown":
                raise ConsoleError(409, "ambiguous", AMBIGUOUS)
            if action == "pending":
                return jsonify(error="pending-send", message="Resolve the earlier send for this account first.",
                               pendingSends=receipt), 409
            if action == "confirmed":
                return jsonify(receipt)
            try:
                posted = provider.send(key, account, text, reply_to, images)
            except ConsoleError as error:
                if not error.uncertain:
                    store.release(request_id)
                mark_expired(key, account, identity, error)
                raise
            receipt = {"account": account.handle, "uri": posted["uri"], "url": posted["url"]}
            store.confirm(request_id, receipt)
            return jsonify(receipt)

    return app


app = create_app()
