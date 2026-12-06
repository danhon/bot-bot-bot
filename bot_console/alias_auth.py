"""Exchange a Tailscale-authorized sign-in for an operator session on the alias."""

from contextlib import closing
from hashlib import sha256
import os
from pathlib import Path
import re
from secrets import token_hex
import sqlite3
import stat
from time import time
from urllib.parse import urlencode, urlsplit

from flask import Flask, abort, jsonify, redirect, request, send_from_directory
from itsdangerous import BadData, URLSafeTimedSerializer


STATE_COOKIE = "__Host-bot-console-state"
SESSION_COOKIE = "__Host-bot-console-session"
STATE_TTL = 300
TICKET_TTL = 120
SESSION_TTL = 8 * 60 * 60
NONCE = re.compile(r"[a-f0-9]{64}")
STATIC = Path(__file__).with_name("static")
COOKIE_OPTIONS = {"secure": True, "httponly": True, "samesite": "Lax", "path": "/"}


def _signing_key(path: Path) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_uid != os.geteuid() or info.st_size != 32):
            raise PermissionError("Alias signing requires a mode-600, owner-only 32-byte key")
        key = stream.read(33)
    if len(key) != 32:
        raise PermissionError("Alias signing requires a 32-byte key")
    return key


def _valid_origin(origin: str) -> bool:
    url = urlsplit(origin)
    return (url.scheme == "https" and bool(url.hostname) and not url.username and not url.password
            and origin == f"https://{url.netloc}")


def _unseal(signer: URLSafeTimedSerializer, value: object, ttl: int) -> dict | None:
    if not isinstance(value, str) or not value or len(value) > 2048:
        return None
    try:
        data = signer.loads(value, max_age=ttl)
    except BadData:
        return None
    return data if isinstance(data, dict) else None


class AliasAuthentication:
    def __init__(self, state_dir: Path, operator: str, alias_origin: str):
        key = _signing_key(state_dir / "alias-signing.key")
        self.state = self._serializer(key, "state")
        self.ticket = self._serializer(key, "ticket")
        self.session = self._serializer(key, "session")
        self.context = {"operator": operator.casefold(), "origin": alias_origin}
        self.database = state_dir / "alias-grants.sqlite3"

    @staticmethod
    def _serializer(key: bytes, use: str) -> URLSafeTimedSerializer:
        return URLSafeTimedSerializer(key, salt=f"bot-console-alias-v1-{use}",
                                      signer_kwargs={"digest_method": sha256})

    def authenticated(self) -> bool:
        return _unseal(self.session, request.cookies.get(SESSION_COOKIE), SESSION_TTL) == self.context

    def consume(self, state: str) -> bool:
        now = int(time())
        with closing(sqlite3.connect(self.database, timeout=5)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS redeemed (state TEXT PRIMARY KEY, expires INTEGER NOT NULL)")
            db.execute("DELETE FROM redeemed WHERE expires < ?", (now,))
            # Consume the browser state across every ticket the authorizer minted for it.
            digest = sha256(state.encode("ascii")).hexdigest()
            return db.execute("INSERT OR IGNORE INTO redeemed VALUES (?, ?)",
                              (digest, now + STATE_TTL)).rowcount == 1


def install_alias_auth(app: Flask, *, ingress: str, canonical_origin: str, alias_origin: str,
                       state_dir: Path, operator: str) -> AliasAuthentication:
    if (ingress not in {"canonical", "alias"} or not operator.strip() or canonical_origin == alias_origin
            or not _valid_origin(canonical_origin) or not _valid_origin(alias_origin)):
        raise ValueError("Alias sign-in requires an operator and distinct HTTPS origins")
    auth = AliasAuthentication(state_dir, operator, alias_origin)

    if ingress == "canonical":
        @app.get("/sign-in/authorize")
        def authorize_alias():
            state = request.args.get("state", "")
            if not NONCE.fullmatch(state):
                abort(400)
            # The canonical ingress's operator gate must have admitted this request.
            ticket = auth.ticket.dumps({**auth.context, "state": state})
            return redirect(f"{alias_origin}/sign-in/finish#{urlencode({'ticket': ticket})}", code=303)

        return auth

    @app.get("/sign-in")
    def start_alias_sign_in():
        state = token_hex(32)
        response = redirect(f"{canonical_origin}/sign-in/authorize?{urlencode({'state': state})}", code=303)
        response.set_cookie(STATE_COOKIE, auth.state.dumps({**auth.context, "state": state}),
                            max_age=STATE_TTL, **COOKIE_OPTIONS)
        return response

    @app.get("/sign-in/finish")
    def alias_finish_page():
        return send_from_directory(STATIC, "alias-finish.html")

    @app.get("/sign-in/finish.js")
    def alias_finish_script():
        return send_from_directory(STATIC, "alias-finish.js")

    @app.post("/sign-in/finish")
    def finish_alias_sign_in():
        request.max_content_length = 4096
        payload = request.get_json(silent=True)
        token = payload.get("ticket") if isinstance(payload, dict) else None
        ticket = _unseal(auth.ticket, token, TICKET_TTL)
        state = ticket.get("state") if ticket is not None else None
        if not isinstance(state, str) or not NONCE.fullmatch(state):
            abort(403)
        expected = {**auth.context, "state": state}
        if (ticket != expected
                or _unseal(auth.state, request.cookies.get(STATE_COOKIE), STATE_TTL) != expected
                or not auth.consume(state)):
            abort(403)
        response = jsonify(ok=True)
        response.delete_cookie(STATE_COOKIE, **COOKIE_OPTIONS)
        response.set_cookie(SESSION_COOKIE, auth.session.dumps(auth.context),
                            max_age=SESSION_TTL, **COOKIE_OPTIONS)
        return response

    @app.post("/sign-in/sign-out")
    def sign_out_alias():
        response = jsonify(ok=True)
        response.delete_cookie(SESSION_COOKIE, **COOKIE_OPTIONS)
        response.delete_cookie(STATE_COOKIE, **COOKIE_OPTIONS)
        return response

    @app.get("/sign-in/signed-out")
    def alias_signed_out_page():
        return send_from_directory(STATIC, "alias-signed-out.html")

    return auth
