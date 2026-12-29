# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The local preview: a loopback web server for one game build.

``start(folder)`` serves the build at ``http://127.0.0.1:<port>/<token>/``
with the headers of Mixar's play host, so a game that runs here runs when it
is published. A rebuilt game is swapped in at the same URL. The playtest
bridge (``bridge.py``) answers under ``/<token>/__bridge/``.

Runs on daemon threads and never touches ``bpy``; every function here may be
called from the main thread and returns at once.
"""

from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import shutil
import socketserver
import stat
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, NamedTuple, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlsplit

from mixar.config.logging_config import get_logger

from .bridge import BridgeHub, PageGone, UnknownSession, valid_session

logger = get_logger(__name__)

HOST = "127.0.0.1"
BRIDGE_PATH = "__bridge"
#: What the play host sends with every game file (backend ``game_shares``, ``GAME_HEADERS``).
GAME_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval' blob:; "
        "worker-src 'self' blob:; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; media-src 'self' blob: data:; "
        "connect-src 'self' blob: data:; frame-ancestors 'self'"),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "SAMEORIGIN",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}
#: Explicit, because ``mimetypes`` reads the Windows registry, where ``.js`` is
#: often ``text/plain`` and a browser then refuses the module.
MIME_TYPES = {
    ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8", ".txt": "text/plain; charset=utf-8",
    ".wasm": "application/wasm", ".glb": "model/gltf-binary", ".gltf": "model/gltf+json",
    ".bin": "application/octet-stream", ".ktx2": "image/ktx2", ".hdr": "image/vnd.radiance",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
    ".gif": "image/gif", ".svg": "image/svg+xml", ".ico": "image/x-icon", ".avif": "image/avif",
    ".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".wav": "audio/wav", ".m4a": "audio/mp4",
    ".mp4": "video/mp4", ".webm": "video/webm",
    ".woff": "font/woff", ".woff2": "font/woff2", ".ttf": "font/ttf", ".otf": "font/otf",
}
#: A build is flat: one name, no separators, no leading dot (contract section 2).
FILE_NAME = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,127}\Z")
#: Largest bridge request bodies: a ``reply`` may carry a screenshot.
MAX_BODY = {"hello": 128 * 1024, "reply": 4 * 1024 * 1024}
MAX_NOTED = 32


class PreviewHandle(NamedTuple):
    url: str
    port: int
    token: str


class _Mount:
    """One served folder and what its page asked for."""

    def __init__(self, folder: str):
        self.folder = folder
        self.served: List[str] = []
        self.missing: List[str] = []

    def note(self, name: str, found: bool) -> None:
        names = self.served if found else self.missing
        if name not in names and len(names) < MAX_NOTED:
            names.append(name)


class _HTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False
    # On Windows SO_REUSEADDR lets another process take the port; a fresh
    # ephemeral port needs it nowhere.
    allow_reuse_address = False
    request_queue_size = 64

    def __init__(self):
        self.hub = BridgeHub()
        self.mounts: Dict[str, _Mount] = {}
        self.stopping = False
        super().__init__((HOST, 0), _Handler)

    def server_bind(self):
        # Not HTTPServer.server_bind: its getfqdn() may wait seconds for DNS.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = HOST, self.server_address[1]

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if not isinstance(exc, OSError):  # a browser closing a socket is not news
            logger.debug("game preview request failed: %s", exc.__class__.__name__)

    def mount_of(self, token: str) -> Optional[_Mount]:
        found = None
        for known, mount in list(self.mounts.items()):
            if hmac.compare_digest(known.encode("utf-8"), token.encode("utf-8", "replace")):
                found = mount
        return found


class _Handler(BaseHTTPRequestHandler):
    # HTTP/1.0: one request per connection, so no handler outlives ``stop``.
    server_version = "MixarPreview"
    sys_version = ""
    disable_nagle_algorithm = True
    timeout = 30

    def log_message(self, *_args):
        pass  # the request line carries the token

    # --- Replies
    def _head(self, status: int, content_type: str, length: int,
              headers: Tuple[Tuple[str, str], ...] = ()) -> None:
        self.send_response(status)
        for name, value in (*GAME_HEADERS.items(), ("Cache-Control", "no-store"), *headers):
            self.send_header(name, value)
        if status != 204:
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(length))
        self.end_headers()

    def _send(self, status: int, body: bytes = b"", content_type: str = "text/plain; charset=utf-8",
              headers: Tuple[Tuple[str, str], ...] = ()) -> None:
        self._head(status, content_type, len(body), headers)
        if body and self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, payload: Any) -> None:
        self._send(status, json.dumps(payload).encode("utf-8"), MIME_TYPES[".json"])

    # --- Admission
    def _route(self) -> Optional[Tuple[_Mount, List[str], str]]:
        """``(mount, path parts after the token, query)``, or None once refused."""
        server = self.server
        port = server.server_port
        hosts = self.headers.get_all("Host") or []
        # An attacker's hostname pointed at 127.0.0.1 arrives with that name.
        if server.stopping or len(hosts) != 1 or hosts[0] not in (f"{HOST}:{port}", f"localhost:{port}"):
            self._send(403, b"Forbidden")
            return None
        origin = self.headers.get("Origin")
        if origin and origin not in (f"http://{HOST}:{port}", f"http://localhost:{port}"):
            self._send(403, b"Forbidden")
            return None
        try:
            parsed = urlsplit(self.path)
            path = unquote(parsed.path, errors="strict")
        except (ValueError, UnicodeDecodeError):
            self._send(400, b"Bad request")
            return None
        parts = path.split("/")
        mount = server.mount_of(parts[1]) if len(parts) > 1 and parts[0] == "" else None
        if mount is None:
            self._send(404, b"Not found")
            return None
        return mount, parts[2:], parsed.query

    def do_GET(self):  # noqa: N802 (http.server API)
        route = self._route()
        if route is None:
            return
        mount, parts, query = route
        if not parts:  # "/<token>": relative URLs need the slash
            location = f"/{self.path.split('/')[1].split('?')[0]}/" + (f"?{query}" if query else "")
            self._send(308, headers=(("Location", location),))
        elif parts[0] == BRIDGE_PATH:
            if parts[1:] == ["poll"] and self.command == "GET":
                self._poll(query)
            else:
                self._send(404, b"Not found")
        elif len(parts) == 1:
            self._file(mount, parts[0] or "index.html")
        else:
            self._send(404, b"Not found")

    do_HEAD = do_GET

    def do_POST(self):  # noqa: N802
        route = self._route()
        if route is None:
            return
        _mount, parts, _query = route
        if len(parts) != 2 or parts[0] != BRIDGE_PATH or parts[1] not in MAX_BODY:
            self._send(404, b"Not found")
            return
        payload = self._body(MAX_BODY[parts[1]])
        if payload is None:
            return
        try:
            if parts[1] == "hello":
                self.server.hub.hello(payload)
                self._json(200, {"ok": True})
            else:
                self._json(200, {"ok": True, "used": self.server.hub.reply(payload)})
        except PageGone:
            self._json(410, {"ok": False})
        except ValueError:
            self._json(400, {"ok": False})

    # --- Files
    def _file(self, mount: _Mount, name: str) -> None:
        handle = _open_build_file(mount.folder, name)
        if handle is None:
            mount.note(name[:128], False)
            self._send(404, b"Not found")
            return
        with handle:
            mount.note(name, True)
            extension = os.path.splitext(name)[1].lower()
            self._head(200, MIME_TYPES.get(extension, "application/octet-stream"),
                       os.fstat(handle.fileno()).st_size)
            if self.command != "HEAD":
                shutil.copyfileobj(handle, self.wfile, 256 * 1024)

    # --- The bridge
    def _poll(self, query: str) -> None:
        values = parse_qs(query)
        session = (values.get("session") or [""])[0]
        if not valid_session(session):
            self._send(400, b"Bad session")
            return
        try:
            command = self.server.hub.poll(session, (values.get("page") or [""])[0])
        except UnknownSession:
            self._send(409, b"Say hello first")
        except PageGone:
            self._send(410, b"Gone")
        else:
            if command is None:
                self._send(204)
            else:
                self._json(200, command)

    def _body(self, limit: int) -> Optional[Dict[str, Any]]:
        try:
            length = int(self.headers.get("Content-Length") or "")
        except ValueError:
            length = -1
        if self.headers.get("Transfer-Encoding") or length < 0:
            self._json(411, {"ok": False})
            return None
        if length > limit:
            self._json(413, {"ok": False})
            return None
        try:
            payload = json.loads(self.rfile.read(length))
        except (ValueError, RecursionError):
            payload = None
        if not isinstance(payload, dict):
            self._json(400, {"ok": False})
            return None
        return payload


def _open_build_file(folder: str, name: str):
    """The build file ``name`` opened for reading, or None.

    One path segment of safe characters cannot leave the folder, and a
    symlink is refused whatever it points at.
    """
    if not FILE_NAME.match(name):
        return None
    try:
        path = os.path.join(folder, name)
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return None
        return open(path, "rb")
    except OSError:
        return None


class PreviewServer:
    """The server's life: at most one socket, any number of served folders."""

    def __init__(self):
        self._lock = threading.Lock()
        self._httpd: Optional[_HTTPServer] = None
        self._token = ""

    def start(self, folder: str) -> PreviewHandle:
        """Serve ``folder``. Already running: swap it in at the same URL."""
        mount = _checked(folder)
        with self._lock:
            if self._httpd is None:
                httpd = _HTTPServer()
                threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.1},
                                 name="mixar-game-preview", daemon=True).start()
                self._httpd, self._token = httpd, secrets.token_urlsafe(18)
            self._httpd.mounts[self._token] = mount
            return self._handle(self._token)

    def swap(self, folder: str) -> PreviewHandle:
        """Serve another build at the current URL."""
        if self._httpd is None:
            raise RuntimeError("The preview is not running")
        return self.start(folder)

    def mount(self, folder: str) -> PreviewHandle:
        """A second address for ``folder`` that later swaps do not touch: a
        playtest must load every file from the build it was asked to test."""
        mount = _checked(folder)
        with self._lock:
            if self._httpd is None:
                raise RuntimeError("The preview is not running")
            token = secrets.token_urlsafe(18)
            self._httpd.mounts[token] = mount
            return self._handle(token)

    def unmount(self, token: str) -> None:
        with self._lock:
            if self._httpd is not None and token != self._token:
                self._httpd.mounts.pop(token, None)

    def current(self) -> Optional[PreviewHandle]:
        with self._lock:
            return self._handle(self._token) if self._httpd is not None else None

    @property
    def hub(self) -> Optional[BridgeHub]:
        httpd = self._httpd
        return httpd.hub if httpd is not None else None

    def requests(self, token: str) -> Tuple[List[str], List[str]]:
        """``(served, missing)`` file names asked for at this address."""
        httpd = self._httpd
        mount = httpd.mounts.get(token) if httpd is not None else None
        return (list(mount.served), list(mount.missing)) if mount is not None else ([], [])

    def stop(self) -> bool:
        """Stop serving; True when it was running. Closes on its own thread."""
        with self._lock:
            httpd, self._httpd, self._token = self._httpd, None, ""
        if httpd is None:
            return False
        httpd.stopping = True
        httpd.hub.close()

        def close():
            httpd.shutdown()  # waits for the accept loop, never for a request
            httpd.server_close()

        try:
            threading.Thread(target=close, name="mixar-game-preview-stop", daemon=True).start()
        except RuntimeError:  # the interpreter is shutting down: no new threads
            httpd.server_close()
        return True

    def _handle(self, token: str) -> PreviewHandle:
        port = self._httpd.server_port
        return PreviewHandle(f"http://{HOST}:{port}/{token}/", port, token)


def _checked(folder: str) -> _Mount:
    folder = os.path.realpath(folder)
    if not os.path.isfile(os.path.join(folder, "index.html")):
        raise ValueError("The folder is not a game build")
    return _Mount(folder)


_server = PreviewServer()


def get_server() -> PreviewServer:
    return _server


def start(folder: str) -> PreviewHandle:
    return _server.start(folder)


def swap(folder: str) -> PreviewHandle:
    return _server.swap(folder)


def stop() -> bool:
    return _server.stop()


def current() -> Optional[PreviewHandle]:
    return _server.current()
