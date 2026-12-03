"""Private Bluesky session storage shared by timer and interactive runs."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from functools import partial
import fcntl
import json
import os
from pathlib import Path
import stat
import tempfile

from atproto_post import Session

from utils.bluesky import Account, AccountError


def load_session(path: Path, account: Account) -> Session | None:
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(mode) or stat.S_IMODE(mode) != 0o600:
        raise AccountError("The saved Bluesky session needs a private regular file")
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        session = Session(**saved)
    except (ValueError, TypeError):
        return None
    if not all(isinstance(value, str) and value for value in asdict(session).values()):
        return None
    if (session.pds != account.pds.rstrip("/") or session.handle.casefold() != account.handle.casefold()
            or (account.did and session.did != account.did)):
        return None
    return session


def save_session(path: Path, session: Session) -> None:
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(asdict(session), stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)


@contextmanager
def use_session(state: Path, bot_id: str, account: Account) -> Iterator[dict]:
    directory = state / "sessions"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    mode = directory.lstat().st_mode
    if not stat.S_ISDIR(mode) or stat.S_IMODE(mode) != 0o700:
        raise AccountError("The Bluesky session directory needs mode 700")
    path = directory / f"{bot_id}.json"
    lock = os.open(path.with_suffix(".lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield {"session": load_session(path, account), "on_session": partial(save_session, path)}
    finally:
        os.close(lock)
