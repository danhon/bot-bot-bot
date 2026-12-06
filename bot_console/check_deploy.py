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


def private_directory(path: Path, uid: int, purpose: str) -> None:
    message = f"The console {purpose} must be a mode-700 directory owned by the console UID."
    try:
        mode = path.lstat()
    except OSError as exc:
        raise ValueError(message) from exc
    if not stat.S_ISDIR(mode.st_mode) or stat.S_IMODE(mode.st_mode) != 0o700 or mode.st_uid != uid:
        raise ValueError(message)


def alias_signing_key(state: Path, uid: int) -> None:
    message = "Create a mode-600, console-owned 32-byte alias-signing.key in the console data directory."
    try:
        mode = (state / "alias-signing.key").lstat()
    except OSError as exc:
        raise ValueError(message) from exc
    if (not stat.S_ISREG(mode.st_mode) or stat.S_IMODE(mode.st_mode) != 0o600 or
            mode.st_uid != uid or mode.st_size != 32):
        raise ValueError(message)


def validate(app: dict) -> None:
    environment = app["environment"]
    operator = environment.get("BOT_CONSOLE_OPERATOR", "")
    if not operator or any(char.isspace() for char in operator):
        raise ValueError("Set BOT_CONSOLE_OPERATOR to one exact Tailscale login.")
    origin = environment.get("BOT_CONSOLE_ORIGIN", "")
    if not https_origin(origin):
        raise ValueError("Set BOT_CONSOLE_ORIGIN to an HTTPS hostname and optional port.")
    mounts = {volume["target"]: Path(volume["source"]) for volume in app["volumes"]}
    state = mounts["/state"]
    uid = int(app["user"].split(":")[0])
    private_directory(state, uid, "data directory")
    if environment.get("BOT_CONSOLE_INGRESS") == "alias":
        socket_root = state.resolve().parent
        sources = [source.resolve() for source in mounts.values()]
        if ("/socket" in mounts or state.name != "data" or
                any(socket_root.is_relative_to(source) or source == socket_root / "serve.sock" for source in sources)):
            raise ValueError("The alias must mount only the data directory for console state.")
    else:
        socket = mounts["/socket"]
        if state != socket / "data":
            raise ValueError("Mount the console data subdirectory separately from the socket directory.")
        private_directory(socket, uid, "socket directory")
    alias_origin = environment.get("BOT_CONSOLE_ALIAS_ORIGIN", "")
    if alias_origin:
        if not https_origin(alias_origin) or alias_origin == origin:
            raise ValueError("Set BOT_CONSOLE_ALIAS_ORIGIN to the distinct browser HTTPS origin.")
        alias_signing_key(state, uid)


def main() -> int:
    try:
        app = json.load(sys.stdin)["services"]["app"]
    except (ValueError, TypeError, KeyError):
        print("Could not read the console's Compose configuration.", file=sys.stderr)
        return 1
    try:
        validate(app)
    except (KeyError, TypeError):
        print("The console's Compose configuration is missing a required setting.", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
