# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The real preview server on loopback, spoken to with a hand-written client."""

import json
import os
import socket
import threading
import time

import pytest

from mixar.modules.game_engine.core import preview_server
from mixar.modules.game_engine.core.preview_server import PreviewServer

CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval' blob:; worker-src 'self' blob:; "
       "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob: data:; "
       "connect-src 'self' blob: data:")


def make_build(root, name="build", title="one"):
    folder = root / name
    folder.mkdir()
    (folder / "index.html").write_text(f"<title>{title}</title>", encoding="utf-8")
    (folder / "engine.js").write_text("export {};", encoding="utf-8")
    (folder / "draco_decoder.wasm").write_bytes(b"\0asm")
    (folder / "scene.glb").write_bytes(b"glTF" * 200_000)
    (folder / "game.json").write_text("{}", encoding="utf-8")
    return folder


@pytest.fixture
def build(tmp_path):
    (tmp_path / "secret.txt").write_text("secret", encoding="utf-8")
    return make_build(tmp_path)


@pytest.fixture
def server(build):
    srv = PreviewServer()
    srv.start(str(build))
    yield srv
    srv.stop()


def request(port, target, method="GET", host=None, headers=(), body=b""):
    """One raw request, so nothing tidies the path or the Host on the way."""
    lines = [f"{method} {target} HTTP/1.1"]
    if host != "":
        lines.append(f"Host: {host or f'127.0.0.1:{port}'}")
    lines += [f"{name}: {value}" for name, value in headers]
    if body or method == "POST":
        lines.append(f"Content-Length: {len(body)}")
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body)
        data = b""
        while chunk := sock.recv(65536):
            data += chunk
    head, _, payload = data.partition(b"\r\n\r\n")
    first, *rest = head.decode("latin-1").split("\r\n")
    return int(first.split(" ")[1]), dict(line.split(": ", 1) for line in rest), payload


def post(handle, what, payload, **kwargs):
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return request(handle.port, f"/{handle.token}/__bridge/{what}", "POST", body=body, **kwargs)


def test_files_come_with_the_play_hosts_headers(server):
    handle = server.current()
    assert handle.url == f"http://127.0.0.1:{handle.port}/{handle.token}/"
    assert len(handle.token) >= 20
    status, headers, body = request(handle.port, f"/{handle.token}/")
    assert (status, body) == (200, b"<title>one</title>")
    assert headers["Content-Security-Policy"].startswith(CSP)
    assert "unsafe-eval'" not in headers["Content-Security-Policy"].replace("wasm-unsafe-eval'", "")
    assert headers["Cache-Control"] == "no-store"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert "Cross-Origin-Opener-Policy" not in headers
    assert "Access-Control-Allow-Origin" not in headers


@pytest.mark.parametrize("name, mime", [
    ("index.html", "text/html; charset=utf-8"), ("engine.js", "text/javascript; charset=utf-8"),
    ("draco_decoder.wasm", "application/wasm"), ("scene.glb", "model/gltf-binary"),
    ("game.json", "application/json; charset=utf-8")])
def test_mime_types_do_not_depend_on_the_machine(server, monkeypatch, name, mime):
    import mimetypes
    monkeypatch.setattr(mimetypes, "guess_type", lambda *_a, **_k: ("text/plain", None))
    handle = server.current()
    status, headers, body = request(handle.port, f"/{handle.token}/{name}?v=1")
    assert (status, headers["Content-Type"]) == (200, mime)
    assert int(headers["Content-Length"]) == len(body)


def test_head_sends_no_body(server):
    handle = server.current()
    status, headers, body = request(handle.port, f"/{handle.token}/scene.glb", "HEAD")
    assert (status, headers["Content-Length"], body) == (200, "800000", b"")


def test_only_this_address_by_its_own_name(server):
    handle = server.current()
    path = f"/{handle.token}/"
    assert request(handle.port, path, host=f"localhost:{handle.port}")[0] == 200
    for host in ("evil.example", f"evil.example:{handle.port}", "127.0.0.1", f"127.0.0.1:{handle.port + 1}",
                 f"127.0.0.1.evil.example:{handle.port}", ""):
        assert request(handle.port, path, host=host)[0] == 403, host
    twice = request(handle.port, path, headers=[("Host", "evil.example")])
    assert twice[0] == 403
    assert request(handle.port, path, headers=[("Origin", "https://evil.example")])[0] == 403
    assert request(handle.port, path, headers=[("Origin", f"http://127.0.0.1:{handle.port}")])[0] == 200


def test_nothing_without_the_token(server):
    handle = server.current()
    for path in ("/", "/index.html", "/wrong/", "/wrong/index.html", "//index.html", f"/{handle.token[:-1]}/",
                 "/__bridge/poll", "/%E9/", "/%ff%fe/"):
        assert request(handle.port, path)[0] in (400, 404), path
    status, headers, _ = request(handle.port, f"/{handle.token}?mxbridge=a")
    assert (status, headers["Location"]) == (308, f"/{handle.token}/?mxbridge=a")


def test_nothing_outside_the_build(server, build):
    handle = server.current()
    try:
        os.symlink(build.parent / "secret.txt", build / "link.txt")
        os.symlink(build.parent, build / "linked")
    except OSError:
        pass  # Windows without the privilege
    (build / "sub").mkdir()
    (build / "sub" / "deep.txt").write_text("deep", encoding="utf-8")
    (build / ".hidden").write_text("hidden", encoding="utf-8")
    for tail in ("../secret.txt", "%2e%2e/secret.txt", "..%2fsecret.txt", "..%5csecret.txt", "..\\secret.txt",
                 "./../secret.txt", "link.txt", "linked/secret.txt", "sub", "sub/", "sub/deep.txt", ".hidden",
                 "%00", "engine.js%00.html", "engine.js/", "C:%5cWindows%5cwin.ini", "//etc/passwd", "nothing.js"):
        status, _headers, body = request(handle.port, f"/{handle.token}/{tail}")
        assert status in (400, 404), tail
        assert b"secret" not in body
    assert "nothing.js" in server.requests(handle.token)[1]


def test_only_a_game_build_is_served(tmp_path):
    srv = PreviewServer()
    with pytest.raises(ValueError):
        srv.start(str(tmp_path))
    assert srv.current() is None


def test_a_rebuilt_game_is_served_at_the_same_address(server, build):
    before = server.current()
    pinned = server.mount(str(build))
    second = make_build(build.parent, "second", "two")
    assert server.swap(str(second)) == before
    assert server.start(str(second)) == before
    assert request(before.port, f"/{before.token}/")[2] == b"<title>two</title>"
    # A playtest's own address keeps the build it was given.
    assert request(pinned.port, f"/{pinned.token}/")[2] == b"<title>one</title>"
    server.unmount(pinned.token)
    assert request(pinned.port, f"/{pinned.token}/")[0] == 404
    server.unmount(before.token)  # the preview's own address is not a playtest's to take
    assert request(before.port, f"/{before.token}/")[0] == 200


def test_the_bridge_round_trip_over_http(server):
    handle = server.current()
    poll = f"/{handle.token}/__bridge/poll?session=tab-1&page=p"
    assert request(handle.port, poll)[0] == 409  # say hello first
    assert post(handle, "hello", {"session": "tab-1", "page": "p", "state": "ready"})[0] == 200
    out = {}
    thread = threading.Thread(target=lambda: out.update(server.hub.send("tab-1", "status", timeout=5)), daemon=True)
    thread.start()
    status, _headers, body = request(handle.port, poll)
    command = json.loads(body)
    assert (status, command["cmd"]) == (200, "status")
    reply = {"session": "tab-1", "id": command["id"], "ok": True, "result": {"a": 1}}
    assert json.loads(post(handle, "reply", reply)[2])["used"] is True
    thread.join(3)
    assert out == {"a": 1}


def test_the_bridge_refuses_what_it_does_not_know(server):
    handle = server.current()
    big = b"[" + b"1," * (preview_server.MAX_BODY["hello"] // 2) + b"1]"
    assert post(handle, "eval", {"session": "a"})[0] == 404
    assert post(handle, "poll", {"session": "a"})[0] == 404
    assert post(handle, "hello", {"session": "../a"})[0] == 400
    for bad in (b"not json", b"[1]", b"\xff\xfe", b"[" * 5000):
        assert post(handle, "hello", bad)[0] == 400
    assert post(handle, "hello", {"session": "a"}, headers=[("Origin", "https://evil.example")])[0] == 403
    assert post(handle, "hello", {"session": "a"}, host="evil.example")[0] == 403
    assert request(handle.port, f"/{handle.token}/index.html", "POST")[0] == 404
    assert request(handle.port, f"/{handle.token}/__bridge/poll?session=a%2Fb")[0] == 400
    assert request(handle.port, f"/{handle.token}/__bridge/hello")[0] == 404
    with socket.create_connection(("127.0.0.1", handle.port), timeout=5) as sock:
        # Refused on the declared size, before a byte of it is read.
        sock.sendall((f"POST /{handle.token}/__bridge/hello HTTP/1.1\r\nHost: 127.0.0.1:{handle.port}\r\n"
                      f"Content-Length: {len(big)}\r\n\r\n").encode())
        assert b" 413 " in sock.recv(4096).split(b"\r\n")[0]


def test_starting_and_stopping_never_block_the_caller(build, monkeypatch):
    monkeypatch.setattr(socket, "getfqdn", lambda *_a: time.sleep(5))  # what http.server's own bind would do
    srv = PreviewServer()
    began = time.monotonic()
    handle = srv.start(str(build))
    assert post(handle, "hello", {"session": "tab-1", "page": "p"})[0] == 200
    held = {}
    poll = threading.Thread(target=lambda: held.update(
        status=request(handle.port, f"/{handle.token}/__bridge/poll?session=tab-1&page=p")[0]), daemon=True)
    poll.start()
    time.sleep(0.1)
    stopping = time.monotonic()
    assert srv.stop() is True
    assert time.monotonic() - stopping < 0.1
    assert time.monotonic() - began < 1
    poll.join(3)
    assert held["status"] == 410  # the held poll was let go, and the page told to stop
    assert srv.stop() is False
    assert srv.current() is None and srv.hub is None
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        try:
            socket.create_connection(("127.0.0.1", handle.port), timeout=0.2).close()
        except OSError:
            break
        time.sleep(0.05)
    else:
        pytest.fail("the port is still open")
    again = srv.start(str(build))
    assert again.token != handle.token
    srv.stop()


def test_no_bpy_in_the_threads_side():
    import ast
    folder = os.path.dirname(preview_server.__file__)
    for name in ("preview_server", "bridge", "browser", "playtest", "playtest_steps", "playtest_summary"):
        with open(os.path.join(folder, name + ".py"), encoding="utf-8") as handle:
            tree = ast.parse(handle.read())
        imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        assert "bpy" not in imported, name
