# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Uploading a build to the game host: the real HTTP client, service and worker
against a host on this computer that behaves like ``/api/v1/game-shares``."""

import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from mixar.modules.common.api.client import HTTPClient
from mixar.modules.game_engine.core import publish_api, publish_worker
from mixar.modules.game_engine.core.publish_api import GameShareService, PublishApiError, safe_play_link
from mixar.modules.game_engine.core.publish_state import PublishStore

FILES = {"index.html": b"<!doctype html>", "engine.js": b"export {}", "scene.glb": b"glTF" * 40_000,
         "game.json": b"{}", "rapier.js": b"r" * 9_000, "script_ai.js": b"x"}
ROOT = "/api/v1/game-shares"


class Host:
    """The API and the storage. ``script`` holds answers to give instead of the
    normal ones, by ``"METHOD path"``; each is used once."""

    def __init__(self):
        self.requests, self.stored, self.script = [], {}, {}
        self.live, self.links = {}, {}
        host = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                pass

            def _any(self):
                size = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(size) if size else b""
                status, payload = host.answer(self.command, self.path, dict(self.headers), body)
                data = b"" if payload is None else json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = do_DELETE = _any

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server.handle_error = lambda *_args: None  # a cancelled upload hangs up
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()

    def answer(self, method, path, headers, body):
        plain = path.split("?")[0]
        self.requests.append((method, plain, headers, body))
        scripted = self.script.get(f"{method} {plain.replace(ROOT, '')}") or self.script.get(method)
        if scripted:
            return scripted.pop(0)
        if method == "PUT":
            self.stored[plain.removeprefix("/s3/")] = body
            return 200, None
        rest = plain.removeprefix(ROOT).strip("/").split("/")
        if method == "POST" and rest == [""]:
            asked = json.loads(body)
            share, revision = asked.get("share_id") or str(uuid.uuid4()), uuid.uuid4().hex[:16]
            return self.ok({"share": self.share(share), "revision": revision, "update": "share_id" in asked,
                            "uploads": [{"name": f["name"], "headers": {"Content-Type": "model/gltf-binary"},
                                         "url": f"{self.url}/s3/{revision}/{f['name']}?X-Amz-Signature=secret"}
                                        for f in asked["files"]]})
        if method == "POST" and rest[1:] == ["publish"]:
            self.live[rest[0]] = json.loads(body)["revision"]
            return self.ok(self.share(rest[0]))
        if method == "DELETE" and rest[1:2] == ["upload"]:
            return self.ok({"discarded": True})
        if method == "DELETE":
            self.live.pop(rest[0], None)
            return self.ok(None)
        raise AssertionError((method, path))

    @staticmethod
    def ok(data):
        return 200, {"status": "success", "message": "", "data": data}

    def share(self, share_id):
        live = share_id in self.live
        return {"id": share_id, "slug": "aBcD1234", "status": "live" if live else "uploading",
                "url": "https://play.mixar.test/api/play/aBcD1234/" if live else None}

    def calls(self, method):
        return [path.replace(ROOT, "") for m, path, _h, _b in self.requests if m == method]


def refusal(status, code=None, message="No.", **data):
    return status, {"status": "failure", "message": message, "data": {**data, **({"code": code} if code else {})}}


@pytest.fixture
def host():
    host = Host()
    yield host
    host.server.shutdown()
    host.server.server_close()


@pytest.fixture
def service(host, monkeypatch):
    monkeypatch.setattr("mixar.modules.common.api.client.get_access_token", lambda: "the-token")
    monkeypatch.setattr("mixar.modules.common.api.client.refresh_after_401", lambda *_a: {"success": False})
    return GameShareService(HTTPClient(base_url=host.url, timeout=5, retry_count=0))


@pytest.fixture
def run(tmp_path, service, monkeypatch):
    """Publish a build through the worker; returns how it ended."""
    monkeypatch.setattr(publish_worker, "RETRY_SECONDS", 0.01)
    folder = tmp_path / "build_0123456789abcdef"
    folder.mkdir()
    for name, data in FILES.items():
        (folder / name).write_bytes(data)
    store = PublishStore()

    def publish(share_id="", **options):
        asked = store.request("Canyon Run", 1, 0, share_id)
        assert store.approve(asked.publish_id)
        job = publish_worker.Job(asked.publish_id, "Canyon Run", share_id, str(folder),
                                 tuple((name, len(data)) for name, data in FILES.items()))
        publish_worker.run(job, service, store, **options)
        return store.get(asked.publish_id)

    publish.store, publish.folder = store, folder
    return publish


# -- a publish that works --------------------------------------------------------


def test_every_file_arrives_and_the_game_goes_live(host, run):
    done = run()
    assert (done.status, done.progress, done.error) == ("ready", 1.0, "")
    share_id, revision = next(iter(host.live.items()))
    assert host.stored == {f"{revision}/{name}": data for name, data in FILES.items()}
    assert done.url == "https://play.mixar.test/api/play/aBcD1234/"
    assert done.record == {"share_id": share_id, "slug": "aBcD1234", "url": done.url}
    assert host.calls("DELETE") == []
    created = json.loads(next(body for m, path, _h, body in host.requests if (m, path) == ("POST", ROOT)))
    assert created == {"title": "Canyon Run", "files": [{"name": n, "bytes": len(d)} for n, d in FILES.items()]}


def test_the_storage_gets_the_signed_headers_and_never_the_token(host, run):
    run()
    for method, path, headers, body in host.requests:
        if method == "PUT":
            assert "Authorization" not in headers
            assert headers["Content-Type"] == "model/gltf-binary" and headers["Content-Length"] == str(len(body))
        else:
            assert headers["Authorization"] == "Bearer the-token"


def test_an_update_keeps_its_game_and_knows_the_link_before_it_is_done(host, run, monkeypatch):
    share_id = str(uuid.uuid4())
    host.live[share_id] = "older"
    seen = []
    real = run.store.begin_publishing
    monkeypatch.setattr(run.store, "begin_publishing",
                        lambda pid: seen.append(run.store.get(pid)) or real(pid))
    done = run(share_id)
    assert done.status == "ready" and list(host.live) == [share_id] and host.live[share_id] != "older"
    assert (seen[0].status, seen[0].url) == ("uploading", done.url)
    assert 0.8 < seen[0].progress < 1


# -- a publish that fails ----------------------------------------------------------


def test_a_refused_file_fails_the_publish_and_drops_the_upload(host, run):
    share_id = str(uuid.uuid4())
    host.live[share_id] = "older"
    host.script["PUT"] = [(403, None)]
    done = run(share_id)
    assert (done.status, done.error_code) == ("failed", "upload_failed")
    assert "HTTP 403" in done.error
    assert host.live[share_id] == "older", "the game online before is untouched"
    assert not any(path.endswith("/publish") for path in host.calls("POST"))
    (discarded,) = host.calls("DELETE")
    assert discarded.startswith(f"/{share_id}/upload/")


def test_a_storage_hiccup_is_retried(host, run):
    host.script["PUT"] = [(503, None), (500, None)]
    assert run().status == "ready"
    assert len(host.calls("PUT")) == len(FILES) + 2


def test_an_unclear_publish_is_asked_again_for_the_same_revision(host, run):
    share_id = str(uuid.uuid4())
    host.live[share_id] = "older"
    host.script[f"POST /{share_id}/publish"] = [(504, {"message": "gateway"})]
    assert run(share_id).status == "ready"
    asked = [json.loads(body) for m, path, _h, body in host.requests if path.endswith("/publish")]
    assert len(asked) == 2 and asked[0] == asked[1]


def test_a_refused_publish_is_not_repeated(host, run):
    share_id = str(uuid.uuid4())
    host.script[f"POST /{share_id}/publish"] = [refusal(409, "share_held", "This game is hidden.")]
    done = run(share_id)
    assert (done.status, done.error_code, done.error) == ("failed", "share_held", "This game is hidden.")
    assert len(host.calls("DELETE")) == 1


def test_nothing_is_cleaned_up_when_nothing_was_created(host, run):
    host.script["POST "] = [refusal(403, None, "This title is not allowed.", reason="content_policy")]
    done = run()
    assert (done.status, done.error_code, done.error) == ("failed", "content_policy", "This title is not allowed.")
    assert host.calls("DELETE") == [] and host.calls("PUT") == []


def test_a_failed_cleanup_changes_nothing_for_the_user(host, run):
    host.script["PUT"] = [(403, None)]
    host.script["DELETE"] = [(500, None)]
    assert run().error_code == "upload_failed"


def test_a_build_that_was_deleted_meanwhile_says_so_without_a_path(host, run):
    (run.folder / "scene.glb").unlink()
    done = run()
    assert (done.status, done.error_code) == ("failed", "build_missing")
    assert str(run.folder) not in done.error and "/" not in done.error


def test_a_changed_file_is_not_uploaded(host, run):
    (run.folder / "scene.glb").write_bytes(b"other")
    assert run().error_code == "build_missing"
    assert not any(path.endswith("scene.glb") for path in host.calls("PUT"))


def test_a_crash_in_the_worker_still_ends_the_publish(host, run):
    def boom(*_args):
        raise ValueError("/Users/someone/secret")

    done = run(put=boom)
    assert (done.status, done.error_code) == ("failed", "internal_error")
    assert "ValueError" in done.error and "secret" not in done.error
    assert len(host.calls("DELETE")) == 1


# -- cancelling ----------------------------------------------------------------------


def test_cancel_stops_the_upload_and_drops_it(host, run):
    def cancel_midway(*_args):
        run.store.cancel(run.store.latest().publish_id, "-")
        publish_api.put_file(*_args)

    done = run(put=cancel_midway)
    assert (done.status, done.error_code, done.url) == ("cancelled", "cancelled", "")
    assert host.live == {} and len(host.calls("DELETE")) == 1


def test_a_cancel_after_the_last_byte_still_counts(host, run, monkeypatch):
    real = run.store.begin_publishing

    def cancel_first(publish_id):
        assert run.store.cancel(publish_id, "-")
        return real(publish_id)

    monkeypatch.setattr(run.store, "begin_publishing", cancel_first)
    assert run().status == "cancelled" and host.live == {}


def test_a_cancel_once_it_goes_online_is_refused(host, run, monkeypatch):
    real, answers = run.store.begin_publishing, []

    def then_cancel(publish_id):
        begun = real(publish_id)
        answers.append(run.store.cancel(publish_id, "-"))
        return begun

    monkeypatch.setattr(run.store, "begin_publishing", then_cancel)
    assert run().status == "ready" and answers == [False]


# -- what the caller learns from an error --------------------------------------------


@pytest.mark.parametrize("answer, code, text", [
    (refusal(409, "too_many_shares", "You have 20 shared games."), "too_many_shares", "You have 20 shared games."),
    ((409, {"detail": {"status": "failure", "message": "Held.", "data": {"code": "share_held"}}}), "share_held", "Held."),
    ((422, {"detail": {"code": "no_entry", "message": "Needs an index.html."}}), "no_entry", "Needs an index.html."),
    ((413, {"status": "failure", "message": {"code": "too_large", "message": "Too big."}}), "too_large", "Too big."),
    (refusal(429, "too_many_updates", "Later."), "too_many_updates", "Later."),
    ((429, {"status": "failure", "message": "10 per 1 hour"}), "rate_limited", "Too many publishes"),
    (refusal(404, "not_found"), "not_found", "no longer there"),
    ((404, {"status": "failure", "message": "Not Found", "data": {}}), "publishing_unavailable", "not available"),
    (refusal(403, "login_required"), "login_required", "Sign in"),
    ((401, {"message": "expired"}), "login_required", "Sign in"),
    ((500, None), "server_error", "HTTP 500"),
    (refusal(500, None, "Traceback /srv/app"), "server_error", "HTTP 500"),
    ((200, {"status": "success", "data": {"share": {}}}), "malformed", "does not understand"),
    ((200, {"status": "success", "data": {"share": {"id": "../users"}, "revision": "r", "uploads": []}}), "malformed", ""),
])
def test_the_hosts_code_survives(host, service, answer, code, text):
    host.script["POST "] = [answer]
    with pytest.raises(PublishApiError) as refused:
        service.create("Game", [("index.html", 1)])
    told = publish_worker.failure(refused.value.message, refused.value.params, refused.value.code)
    assert told["error_code"] == code and text in told["error"]
    assert "Traceback" not in told["error"]


def test_no_connection_keeps_its_support_code(service, host):
    host.server.shutdown()
    host.server.server_close()
    with pytest.raises(PublishApiError) as refused:
        service.create("Game", [("index.html", 1)])
    assert refused.value.code == "network" and refused.value.support_code.startswith("NET-")


def test_a_share_id_from_a_file_never_becomes_another_route(host, service):
    for bad in ("../../users/me", "", None, "7", "a/b"):
        for call in (lambda: service.remove(bad), lambda: service.publish(bad, "r")):
            with pytest.raises(PublishApiError) as refused:
                call()
            assert refused.value.code == "not_published"
    assert host.requests == []


@pytest.mark.parametrize("url, kept", [
    ("https://play.mixar.games/abc/", True),  # another host than the API: that is the point of it
    ("https://PLAY.mixar.games/abc/", True),
    ("http://play.mixar.games/abc/", False),
    ("javascript:alert(1)", False),
    ("file:///etc/passwd", False),
    ("https://user@play.mixar.games/", False),
    ("https://evil.test\\.mixar.app/", False),
    ("https://play.mixar.games/a b", False),
    ("", False), (None, False), ("https://", False), ("https://[bad", False),
])
def test_only_a_plain_https_link_is_shown(url, kept):
    assert bool(safe_play_link(url)) is kept
