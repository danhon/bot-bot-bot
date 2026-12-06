"""Validate private Compose configuration before starting the console."""

import json
from pathlib import Path
import re
import stat
import sys
from urllib.parse import urlsplit


def https_origin(value: str) -> bool:
    try:
        origin = urlsplit(value)
        host = origin.hostname
        if not host or not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", host):
            return False
        port = origin.port
    except ValueError:
        return False
    suffix = f":{port}" if port else ""
    return value == f"https://{host}{suffix}"


def validate(app: dict) -> None:
    operator = app["environment"].get("BOT_CONSOLE_OPERATOR", "")
    if not operator or any(char.isspace() for char in operator):
        raise ValueError("Set BOT_CONSOLE_OPERATOR to one exact Tailscale login.")
    if not https_origin(app["environment"].get("BOT_CONSOLE_ORIGIN", "")):
        raise ValueError("Set BOT_CONSOLE_ORIGIN to an HTTPS hostname and optional port.")
    state = next(Path(volume["source"]) for volume in app["volumes"] if volume["target"] == "/state")
    uid = int(app["user"].split(":")[0])
    try:
        mode = state.lstat()
    except OSError as exc:
        raise ValueError("Create the mode-700 console state directory before deployment.") from exc
    if not stat.S_ISDIR(mode.st_mode) or stat.S_IMODE(mode.st_mode) != 0o700 or mode.st_uid != uid:
        raise ValueError("The console state directory must have mode 700 and be owned by the console UID.")


def main() -> int:
    try:
        app = json.load(sys.stdin)["services"]["app"]
    except (ValueError, TypeError, KeyError):
        print("Could not read the console's Compose configuration.", file=sys.stderr)
        return 1
    try:
        validate(app)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
