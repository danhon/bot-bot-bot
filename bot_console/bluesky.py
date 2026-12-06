"""Bluesky reads and writes using a console-only session directory."""

from collections import deque
from contextlib import contextmanager
import re
from pathlib import Path
from time import sleep
from urllib.parse import urlsplit

import httpx
from atproto_post import (
    AmbiguousWriteError, BlueskyClient, BlueskyError, Image, PostRef, Session, images_embed,
    post_url, shared_read_limiter,
)

from bot import verify_account
from utils.bluesky import Account, AccountError, post_facets
from utils.claims import MENTION, POST, POST_URI, THREAD, member, strong_ref, valid_did
from utils.session_store import use_session


APPVIEW = "did:web:api.bsky.app#bsky_appview"
EXPIRY = {"ExpiredToken", "InvalidToken"}
PAGE_SIZE = 24
THREAD_SIZE = 40


class ConsoleError(Exception):
    def __init__(self, status: int, error: str, message: str, uncertain: bool = False):
        super().__init__(message)
        self.status = status
        self.error = error
        self.message = message
        self.uncertain = uncertain


def expired() -> ConsoleError:
    return ConsoleError(401, "account_expired", "Reconnect this account in the console.")


def uncertain_send() -> ConsoleError:
    return ConsoleError(
        502, "send_uncertain",
        "Bluesky did not confirm the send. Check the account’s recent posts before sending again.",
        uncertain=True,
    )


def valid_post_uri(uri: object) -> bool:
    return isinstance(uri, str) and re.fullmatch(POST_URI, uri) is not None


def account_identity(view: object) -> dict:
    did, handle = member(view, "did"), member(view, "handle")
    if not valid_did(did) or not isinstance(handle, str) or not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", handle):
        return {}
    avatar = member(view, "avatar")
    try:
        url = urlsplit(avatar) if isinstance(avatar, str) and len(avatar) < 2048 else None
        if url is None or url.scheme != "https" or url.netloc != "cdn.bsky.app":
            avatar = ""
    except ValueError:
        avatar = ""
    name = member(view, "displayName")
    return {"did": did, "handle": handle, "name": name[:128] if isinstance(name, str) else "", "avatar": avatar}


def post_view(view: object) -> dict | None:
    ref = strong_ref(view)
    if not ref:
        return None
    author = account_identity(member(view, "author"))
    if author.get("did") != ref.uri.split("/")[2]:
        return None
    record = member(view, "record")
    text, when = member(record, "text"), member(record, "createdAt")
    if (member(record, "$type") != POST or not isinstance(text, str) or len(text) > 3000
            or not isinstance(when, str) or len(when) > 64):
        return None
    return {"uri": ref.uri, "cid": ref.cid, "text": text, "createdAt": when,
            "url": post_url(ref.uri), "author": author}


def thread_post(node: object) -> dict | None:
    return post_view(member(node, "post")) if member(node, "$type") == THREAD else None


def mentions_account(record: dict, did: str) -> bool:
    facets = member(record, "facets")
    text = member(record, "text")
    if not isinstance(facets, list) or not isinstance(text, str):
        return False
    try:
        encoded = text.encode()
    except UnicodeError:
        return False
    for facet in facets:
        features = member(facet, "features")
        index = member(facet, "index")
        start, end = member(index, "byteStart"), member(index, "byteEnd")
        if (type(start) is int and type(end) is int and 0 <= start < end <= len(encoded)
                and isinstance(features, list) and any(
                    member(feature, "$type") == MENTION and member(feature, "did") == did for feature in features
                )):
            return True
    return False


class Bluesky:
    def __init__(self, state: Path, *, transport=None, read_limiter=None):
        self.state = state
        self.transport = transport
        self.read_limiter = read_limiter or shared_read_limiter()

    def connect(self, key: str, account: Account) -> dict:
        with self._connected(key, account, connecting=True) as (client, _):
            try:
                profile = account_identity(client.get_profile(account.did))
                if profile.get("did") == account.did and profile["handle"].casefold() == account.handle.casefold():
                    return profile
            except BlueskyError:
                pass  # Public profile lag or downtime doesn't invalidate the verified login.
            return {"did": account.did, "handle": account.handle, "name": "", "avatar": ""}

    def disconnect(self, key: str, account: Account) -> None:
        self._validate_key(key)
        try:
            with use_session(self.state, key, account):
                (self.state / "sessions" / f"{key}.json").unlink(missing_ok=True)
        except (AccountError, OSError):
            raise ConsoleError(500, "session_storage", "Could not remove the console session.") from None

    def posts(self, key: str, account: Account) -> list[dict]:
        with self._connected(key, account) as (client, _):
            page = client.get_author_feed(account.did, limit=PAGE_SIZE, filter="posts_with_replies")
            return [post for entry in page.items[:PAGE_SIZE] if (post := post_view(member(entry, "post")))
                    and post["author"]["did"] == account.did]

    def mentions(self, key: str, account: Account) -> list[dict]:
        with self._connected(key, account) as (_, read):
            response = read("app.bsky.notification.listNotifications", {"limit": PAGE_SIZE, "reasons": ["mention"]})
            notes = response.get("notifications")
            if not isinstance(notes, list):
                raise ConsoleError(502, "bluesky_unavailable", "Bluesky returned unreadable notifications.")
            posts = {}
            for note in notes[:PAGE_SIZE]:
                if (member(note, "reason") == "mention" and (post := post_view(note))
                        and mentions_account(member(note, "record"), account.did)):
                    posts.setdefault(post["uri"], post)
            return list(posts.values())

    def thread(self, key: str, account: Account, uri: str) -> list[dict]:
        with self._connected(key, account) as (_, read):
            node, selected = self._thread(read, uri, depth=2, parent_height=10)
            ancestors = {}
            parent = member(node, "parent")
            for _ in range(10):
                post = thread_post(parent)
                if not post or post["uri"] == uri or post["uri"] in ancestors:
                    break
                ancestors[post["uri"]] = post
                parent = member(parent, "parent")
            visible = dict(reversed(ancestors.items()))
            visible[uri] = selected
            queue = deque(self._children(node))
            while queue and len(visible) < THREAD_SIZE:
                child = queue.popleft()
                post = thread_post(child)
                if post and post["uri"] not in visible:
                    visible[post["uri"]] = post
                    queue.extend(self._children(child))
            return list(visible.values())

    def send(self, key: str, account: Account, text: str, reply_to: str | None,
             images: list[tuple[bytes, str, str, int, int]]) -> dict:
        with self._connected(key, account) as (client, read):
            target = self._reply_refs(read, reply_to) if reply_to is not None else None
            options = {}
            if images:
                try:
                    options["embed"] = images_embed([
                        Image(client.upload_blob(data, mime), alt, width, height)
                        for data, mime, alt, width, height in images
                    ])
                except (BlueskyError, ConsoleError):
                    raise
                except Exception:
                    raise ConsoleError(502, "image_upload_failed", "Could not prepare an image for this post.") from None
            facets = post_facets(text)
            try:
                if target is None:
                    result = client.post(text, facets, **options)
                else:
                    parent, root = target
                    result = client.reply_to(parent, text, facets, root=root, **options)
            except AmbiguousWriteError:
                raise
            except BlueskyError as error:
                if error.status == 400 and error.error not in EXPIRY:
                    raise ConsoleError(422, "post_rejected", "Bluesky rejected this post.") from None
                raise
            except ConsoleError:
                raise  # Authentication and identity callbacks failed before a create.
            except Exception:
                # A malformed response encoding can escape the SDK's transport-error handler.
                raise uncertain_send() from None
            ref = strong_ref({"uri": getattr(result, "uri", None), "cid": getattr(result, "cid", None)})
            if not ref or ref.uri.split("/")[2] != account.did:
                raise uncertain_send()
            return {"uri": ref.uri, "url": post_url(ref.uri)}

    @staticmethod
    def _validate_key(key: str) -> None:
        if not isinstance(key, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", key):
            raise ConsoleError(400, "invalid_account", "Invalid console account.")

    @staticmethod
    def _children(node: dict) -> list:
        children = member(node, "replies")
        return children[:THREAD_SIZE] if isinstance(children, list) else []

    @staticmethod
    def _thread(read, uri: str, *, depth: int, parent_height: int) -> tuple[dict, dict]:
        if not valid_post_uri(uri):
            raise ConsoleError(400, "invalid_post", "This is not a Bluesky post URI.")
        result = read("app.bsky.feed.getPostThread", {"uri": uri, "depth": depth, "parentHeight": parent_height})
        node = result.get("thread")
        post = thread_post(node)
        if post is None or post["uri"] != uri:
            raise ConsoleError(404, "post_unavailable", "That post is unavailable in this account’s view.")
        return node, post

    def _reply_refs(self, read, uri: str) -> tuple[PostRef, PostRef]:
        node, post = self._thread(read, uri, depth=0, parent_height=0)
        parent = PostRef(post["uri"], post["cid"])
        reply = member(member(node["post"], "record"), "reply")
        if reply is None:
            return parent, parent
        expected_root = strong_ref(member(reply, "root"))
        if expected_root and strong_ref(member(reply, "parent")) and expected_root.uri != uri:
            root_node, root_post = self._thread(read, expected_root.uri, depth=0, parent_height=0)
            if root_post["cid"] == expected_root.cid and member(member(root_node["post"], "record"), "reply") is None:
                return parent, expected_root
        raise ConsoleError(409, "thread_changed", "Could not verify this thread’s root. Open the thread again.")

    @contextmanager
    def _connected(self, key: str, account: Account, *, connecting: bool = False):
        self._validate_key(key)
        try:
            with use_session(self.state, key, account) as saved:
                # An explicit connect checks the provisioned password, even after a rotation
                # leaves an older PDS session valid.
                session = None if connecting else saved["session"]
                if session is None and not connecting:
                    raise expired()

                def remember(updated: Session) -> None:
                    nonlocal session
                    self._check_identity(updated.did, updated.handle, account)
                    saved["on_session"](updated)
                    session = updated

                def reject_implicit_login(request: httpx.Request) -> None:
                    if not connecting and request.url.path == "/xrpc/com.atproto.server.createSession":
                        raise expired()

                with httpx.Client(transport=self.transport, timeout=8,
                                  event_hooks={"request": [reject_implicit_login]}) as http:
                    client = BlueskyClient(account.pds, account.handle, account.app_password, langs=["en"],
                                           client=http, session=session, on_session=remember, max_retries=1,
                                           read_limiter=self.read_limiter)

                    def verify() -> None:
                        try:
                            verify_account(client, account)
                        except AccountError:
                            raise ConsoleError(409, "wrong_account", "Bluesky returned a different account.") from None

                    verify()

                    def read(method: str, params: dict) -> dict:
                        for attempt in range(2):
                            if session is None:
                                raise expired()
                            sleep(self.read_limiter.reserve())
                            response = http.get(f"{account.pds.rstrip('/')}/xrpc/{method}", params=params, headers={
                                "Authorization": f"Bearer {session.access_jwt}", "Atproto-Proxy": APPVIEW,
                            })
                            try:
                                body = response.json()
                            except ValueError:
                                body = None
                            code = member(body, "error")
                            error = code if isinstance(code, str) else None
                            if response.status_code == 401 or (response.status_code == 400 and error in EXPIRY):
                                if attempt == 0:
                                    verify()
                                continue
                            if response.status_code == 429:
                                raise ConsoleError(429, "rate_limited", "Bluesky is rate limiting this request.")
                            if response.status_code == 404 or error == "NotFound":
                                raise ConsoleError(404, "post_unavailable", "That post is unavailable in this account’s view.")
                            if not response.is_success or not isinstance(body, dict):
                                raise ConsoleError(502, "bluesky_unavailable", "Bluesky could not complete this read.")
                            return body
                        raise expired()

                    yield client, read
        except AmbiguousWriteError:
            raise uncertain_send() from None
        except BlueskyError as error:
            if error.status == 401 or error.error in EXPIRY | {"AuthenticationRequired", "InvalidPassword"}:
                raise expired() from None
            if error.status == 429:
                raise ConsoleError(429, "rate_limited", "Bluesky is rate limiting this request.") from None
            raise ConsoleError(502, "bluesky_unavailable", "Bluesky could not complete this request.") from None
        except httpx.HTTPError:
            raise ConsoleError(502, "bluesky_unavailable", "Could not reach Bluesky.") from None
        except (AccountError, OSError):
            raise ConsoleError(500, "session_storage", "The console session could not be accessed.") from None

    @staticmethod
    def _check_identity(did: str, handle: str, account: Account) -> None:
        if did != account.did or handle.casefold() != account.handle.casefold():
            raise ConsoleError(409, "wrong_account", "Bluesky returned a different account.")
