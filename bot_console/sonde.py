"""Read enrolled bot history from Sonde without giving the browser its token."""

import json
import os
import stat
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from bot_console.bluesky import ConsoleError
from bot_console.check_deploy import https_origin


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class SondeHistory:
    def __init__(self, config):
        self.config = config
        self.opener = build_opener(NoRedirect())

    def page(self, did, kind, cursor):
        try:
            try:
                fd = os.open(self.config, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except FileNotFoundError:
                raise ConsoleError(503, "history-not-configured", "Sonde history is not configured.") from None
            with os.fdopen(fd, "rb") as source:
                mode = os.fstat(source.fileno()).st_mode
                if not stat.S_ISREG(mode) or stat.S_IMODE(mode) != 0o600:
                    raise ValueError("Sonde history configuration requires mode 600")
                config = json.loads(source.read(4096))
            origin, token = config["origin"], config["token"]
            if (not isinstance(origin, str) or not https_origin(origin) or not isinstance(token, str)
                    or not token.isascii() or len(token) < 24):
                raise ValueError("Invalid Sonde history configuration")
            query = {"kind": kind}
            if cursor is not None:
                query["cursor"] = cursor
            url = origin + "/api/v1/bot-history/" + quote(did, safe=":") + "?" + urlencode(query)
            request = Request(url, headers={"Authorization": "Bearer " + token, "Accept": "application/json"})
            with self.opener.open(request, timeout=6) as response:
                page = json.loads(response.read(1_000_000))
            if not isinstance(page["data"], list):
                raise ValueError("Invalid Sonde history response")
            return {
                "enrolled": True, "nextCursor": page["next_cursor"], "lastSyncAt": page["last_sync_at"],
                "events": [{
                    "kind": row["kind"], "direction": row["direction"], "occurredAt": row["occurred_at"],
                    "postUri": row["post_uri"], "text": row["text"], "actor": row["actor"],
                } for row in page["data"]],
            }
        except HTTPError as error:
            with error:
                if error.code in {400, 404}:
                    try:
                        failure = json.loads(error.read(4096))
                        code = failure["error"]["code"]
                        if error.code == 404 and code == "not_enrolled":
                            return {"enrolled": False, "events": [], "nextCursor": None}
                        if error.code == 400 and code in {"bad_cursor", "cursor_mismatch"}:
                            raise ConsoleError(400, "history-cursor", "Refresh history to load a new first page.") from None
                    except (ValueError, KeyError, TypeError):
                        pass
            raise ConsoleError(503, "history-unavailable", "Sonde history is temporarily unavailable.") from None
        except (OSError, KeyError, TypeError, ValueError):
            raise ConsoleError(503, "history-unavailable", "Sonde history is temporarily unavailable.") from None
