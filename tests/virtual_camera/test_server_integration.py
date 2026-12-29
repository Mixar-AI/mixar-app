# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""End-to-end LAN server test over real sockets.

Runs the actual ThreadingHTTPServer on loopback and speaks HTTP + RFC 6455 client
frames at it: static serving, token gating, the upgrade handshake, inbound
control messages landing in the Session, and outbound JSON/binary frames
reaching the client. A separate full-duplex TLS fixture uses a temporary
certificate so it can exercise backpressure without touching bpy paths.
"""

import base64
import json
import socket
import ssl
import struct
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest

from mixar.modules.virtual_camera.core import connection as connection_mod
from mixar.modules.virtual_camera.core import server as server_mod
from mixar.modules.virtual_camera.core.connection import PhoneStream
from mixar.modules.virtual_camera.core.server import VirtualCameraServer


@pytest.fixture
def running_server(monkeypatch):
    monkeypatch.setattr(server_mod.pairing, "lan_addresses", lambda: ["127.0.0.1"])
    monkeypatch.setattr(server_mod.tls_utils, "ensure_certificate", lambda hosts: None)
    srv = VirtualCameraServer()
    assert srv.start()
    yield srv
    srv.stop()
    time.sleep(0.15)  # let the teardown thread release the port


def _http_get(port, path):
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        sock.sendall(
            f"GET {path} HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n".encode()
        )
        data = b""
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            data += chunk
    head, _, body = data.partition(b"\r\n\r\n")
    status = int(head.split(b" ", 2)[1])
    return status, head, body


class _WSClient:
    def __init__(self, port, token, upgrade="websocket"):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        key = base64.b64encode(b"0123456789abcdef").decode()
        self.sock.sendall(
            (
                f"GET /ws?t={token} HTTP/1.1\r\n"
                "Host: x\r\n"
                f"Upgrade: {upgrade}\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n"
            ).encode()
        )
        head = b""
        while b"\r\n\r\n" not in head:
            head += self.sock.recv(4096)
        self.status = int(head.split(b" ", 2)[1])
        self._buf = head.partition(b"\r\n\r\n")[2]

    def send_text(self, payload: dict):
        data = json.dumps(payload).encode()
        mask = b"\xaa\xbb\xcc\xdd"
        head = bytearray([0x81])
        n = len(data)
        if n <= 125:
            head.append(0x80 | n)
        else:
            head.append(0x80 | 126)
            head += struct.pack("!H", n)
        head += mask
        head += bytes(b ^ mask[i & 3] for i, b in enumerate(data))
        self.sock.sendall(bytes(head))

    def recv_frame(self):
        while True:
            if len(self._buf) >= 2:
                length = self._buf[1] & 0x7F
                offset = 2
                if length == 126:
                    if len(self._buf) >= 4:
                        (length,) = struct.unpack_from("!H", self._buf, 2)
                        offset = 4
                    else:
                        length = None
                elif length == 127:
                    if len(self._buf) >= 10:
                        (length,) = struct.unpack_from("!Q", self._buf, 2)
                        offset = 10
                    else:
                        length = None
                if length is not None and len(self._buf) >= offset + length:
                    opcode = self._buf[0] & 0x0F
                    payload = self._buf[offset:offset + length]
                    self._buf = self._buf[offset + length:]
                    return opcode, payload
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("server closed")
            self._buf += chunk

    def close(self):
        self.sock.close()

    def close_code(self, timeout=5):
        """The code of the next close frame; None when the socket just dies."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                opcode, payload = self.recv_frame()
            except (ConnectionError, OSError):
                return None
            if opcode == 0x8:
                return struct.unpack("!H", payload[:2])[0]
        return None


def _wait_connected(srv, timeout=5):
    deadline = time.time() + timeout
    while time.time() < deadline and srv.current_connection() is None:
        time.sleep(0.02)
    assert srv.current_connection() is not None


class TestHTTP:
    def test_index_served_with_no_store(self, running_server):
        status, head, body = _http_get(running_server.state.port, "/")
        assert status == 200
        assert b"Cache-Control: no-store" in head
        assert b"Mixar Virtual Camera" in body

    def test_asset_served_with_content_type(self, running_server):
        status, head, _ = _http_get(running_server.state.port, "/js/app.js")
        assert status == 200
        assert b"javascript" in head.lower()

    def test_traversal_404(self, running_server):
        status, _, _ = _http_get(
            running_server.state.port, "/../../core/server.py"
        )
        assert status == 404

    def test_pairing_url_uses_http_without_tls(self, running_server):
        assert running_server.state.url.startswith("http://127.0.0.1:")


class TestWebSocket:
    def test_tls_controls_arrive_during_backpressure_on_a_picture(self, tmp_path, monkeypatch):
        pytest.importorskip("cryptography")
        monkeypatch.setattr(server_mod.tls_utils, "_cache_dir", lambda: str(tmp_path))
        cert, key = server_mod.tls_utils.ensure_certificate(["127.0.0.1"])
        server = server_mod.server_ssl_context()
        server.load_cert_chain(cert, key)
        client = ssl.create_default_context(cafile=cert)
        a, b = socket.socketpair()
        a.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 8192)
        b.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8192)
        a.settimeout(5)
        b.settimeout(5)
        with (
            server.wrap_socket(a, server_side=True, do_handshake_on_connect=False) as local,
            client.wrap_socket(b, server_hostname="127.0.0.1", do_handshake_on_connect=False) as phone,
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            handshake = pool.submit(local.do_handshake)
            phone.do_handshake()
            handshake.result(timeout=5)
            stalled = threading.Event()
            send = local.send

            def observe_send(data):
                try:
                    return send(data)
                except ssl.SSLWantWriteError:
                    stalled.set()
                    raise

            monkeypatch.setattr(local, "send", observe_send)
            stream = PhoneStream(local, timeout=5)
            picture = bytes(range(256)) * 4096
            writing = pool.submit(stream.sendall, picture)
            assert stalled.wait(2)
            phone.sendall(b"move")
            assert stream.read() == b"move"
            assert not writing.done()
            received = bytearray()
            while len(received) < len(picture):
                chunk = phone.recv(65536)
                assert chunk
                received.extend(chunk)
            writing.result(timeout=5)
            assert received == picture

    def test_picture_does_not_write_during_a_read_or_wait_for_the_next_control(
        self, running_server, monkeypatch,
    ):
        httpd = running_server._httpd
        accept = httpd.get_request
        entered = threading.Event()
        release = threading.Event()
        overlap = threading.Event()

        class CheckedSocket:
            def __init__(self, sock):
                self.sock = sock

            def __getattr__(self, name):
                return getattr(self.sock, name)

            def recv(self, count):
                entered.set()
                release.wait(2)
                return self.sock.recv(count)

            def send(self, data):
                if entered.is_set() and not release.is_set():
                    overlap.set()
                return self.sock.send(data)

            def sendall(self, data):
                if entered.is_set() and not release.is_set():
                    overlap.set()
                return self.sock.sendall(data)

        def wrap():
            sock, address = accept()
            return CheckedSocket(sock), address

        monkeypatch.setattr(httpd, "get_request", wrap)
        client = _WSClient(running_server.state.port, running_server.state.token)
        try:
            assert entered.wait(2)
            running_server.send_stream_frame(b"preview")
            assert not overlap.wait(.1)
            release.set()
            # A quiet phone still sees pictures while the reader awaits data.
            client.sock.settimeout(2)
            assert client.recv_frame() == (2, b"preview")
        finally:
            release.set()
            client.close()

    def test_temporary_read_failure_in_a_control_frame_keeps_the_pairing(self, running_server, monkeypatch):
        # The live picture writer can leave a timed TLS read temporarily
        # unable to progress. Keep the partially read frame and the session.
        httpd = running_server._httpd
        accept = httpd.get_request

        class InterruptedRead:
            def __init__(self, sock):
                self.sock = sock
                self.prefix = 0
                self.interruptions = 0

            def __getattr__(self, name):
                return getattr(self.sock, name)

            def recv(self, count):
                if self.prefix < 3:
                    data = self.sock.recv(3 - self.prefix)
                    self.prefix += len(data)
                    return data
                self.interruptions += 1
                if self.interruptions == 1:
                    raise BlockingIOError("temporarily unavailable")
                if self.interruptions == 2:
                    raise ssl.SSLWantReadError()
                return self.sock.recv(count)

        def wrap():
            sock, address = accept()
            return InterruptedRead(sock), address

        monkeypatch.setattr(httpd, "get_request", wrap)
        client = _WSClient(running_server.state.port, running_server.state.token)
        try:
            client.send_text({"t": "hello", "device": {"ua": "phone"}})
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and not running_server.session.device_info:
                time.sleep(.01)
            assert running_server.session.device_info == {"ua": "phone"}
            assert running_server.state.phone_connected
        finally:
            client.close()

    def test_idle_reader_times_out_and_eof_is_final(self):
        left, right = socket.socketpair()
        with left, right:
            stream = PhoneStream(left, timeout=.05)
            with pytest.raises(TimeoutError):
                stream.read()
            right.shutdown(socket.SHUT_WR)
            assert stream.read() == b""

    @pytest.mark.parametrize("failure", [TimeoutError, ConnectionResetError])
    def test_terminal_socket_failures_are_not_retried(self, failure):
        sock = Mock()
        sock.recv.side_effect = failure()
        with pytest.raises(failure):
            PhoneStream(sock, timeout=1).read()
        sock.recv.assert_called_once()

    def test_partial_write_only_sends_the_unsent_suffix_and_waits_in_tls_direction(self, monkeypatch):
        sock = Mock()
        sock.send.side_effect = [2, ssl.SSLWantWriteError(), ssl.SSLWantReadError(), 3, 1]
        ready = Mock(side_effect=lambda r, w, x, t: (r, w, x))
        monkeypatch.setattr(connection_mod.select, "select", ready)
        PhoneStream(sock, timeout=2).sendall(b"abcdef")
        assert [bytes(call.args[0]) for call in sock.send.call_args_list] == [
            b"abcdef", b"cdef", b"cdef", b"cdef", b"f"
        ]
        assert [call.args[:2] for call in ready.call_args_list] == [([], [sock]), ([sock], [])]

    def test_write_cannot_restart_the_timeout_for_each_short_write(self, monkeypatch):
        sock = Mock()
        sock.send.return_value = 1
        clock = Mock(monotonic=Mock(side_effect=[10, 10, 10.6, 11.2]))
        monkeypatch.setattr(connection_mod, "time", clock)
        with pytest.raises(TimeoutError):
            PhoneStream(sock, timeout=1).sendall(b"abc")
        assert sock.send.call_count == 2

    def test_zero_length_write_ends_the_connection(self):
        sock = Mock()
        sock.send.return_value = 0
        with pytest.raises(ConnectionError):
            PhoneStream(sock, timeout=1).sendall(b"abc")
        sock.send.assert_called_once()

    def test_a_malformed_upgrade_is_refused_with_403(self, running_server):
        client = _WSClient(
            running_server.state.port, running_server.state.token, upgrade="h2c"
        )
        assert client.status == 403
        client.close()

    def test_a_stale_token_gets_close_4001(self, running_server):
        # A 403 reaches the browser as 1006, indistinguishable from a network
        # drop; the phone must be told the pairing is over.
        client = _WSClient(running_server.state.port, "wrong-token")
        assert client.status == 101
        assert client.close_code() == 4001
        assert not running_server.state.phone_connected
        client.close()

    def test_new_pairing_closes_the_phone_with_4002(self, running_server):
        client = _WSClient(running_server.state.port, running_server.state.token)
        assert client.status == 101
        _wait_connected(running_server)
        running_server.drop_connection(reason="re-pairing", code=4002)
        assert client.close_code() == 4002
        client.close()

    def test_stop_closes_the_phone_with_4003(self, running_server):
        client = _WSClient(running_server.state.port, running_server.state.token)
        assert client.status == 101
        _wait_connected(running_server)
        running_server.stop()
        assert client.close_code() == 4003
        client.close()

    def test_handshake_control_and_outbound_frames(self, running_server):
        client = _WSClient(running_server.state.port, running_server.state.token)
        assert client.status == 101

        client.send_text({"t": "hello", "device": {"ua": "pytest"}})
        client.send_text(
            {"t": "ctl", "q": [1, 0, 0, 0], "j1": [0.25, 0], "j2": [0, 0]}
        )

        deadline = time.time() + 5
        session = running_server.session
        while time.time() < deadline:
            if session.connected and session.control_snapshot(time.monotonic()):
                break
            time.sleep(0.02)
        packet = session.control_snapshot(time.monotonic())
        assert packet is not None and packet.j1 == (0.25, 0)
        assert session.device_info == {"ua": "pytest"}
        assert running_server.state.phone_connected

        running_server.send_json({"t": "state", "frame": 7})
        opcode, payload = client.recv_frame()
        assert opcode == 0x1
        assert json.loads(payload)["frame"] == 7

        running_server.send_stream_frame(b"\xff\xd8fakejpeg")
        opcode, payload = client.recv_frame()
        assert opcode == 0x2
        assert payload == b"\xff\xd8fakejpeg"
        client.close()

    def test_new_connection_replaces_old(self, running_server):
        token = running_server.state.token
        first = _WSClient(running_server.state.port, token)
        assert first.status == 101
        second = _WSClient(running_server.state.port, token)
        assert second.status == 101

        # The first client gets a close frame (code 4000) and dies.
        deadline = time.time() + 5
        closed = False
        while time.time() < deadline and not closed:
            try:
                opcode, payload = first.recv_frame()
            except (ConnectionError, OSError):
                closed = True
                break
            if opcode == 0x8:
                assert struct.unpack("!H", payload[:2])[0] == 4000
                closed = True
        assert closed

        running_server.send_json({"t": "state", "frame": 1})
        opcode, _ = second.recv_frame()
        assert opcode == 0x1
        first.close()
        second.close()
