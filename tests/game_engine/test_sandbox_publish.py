# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""An agent script can neither press Publish nor send the publish itself.

The scripts run in the real ``ScriptExecutor``. The requests go through the
real ``HTTPClient`` to a game host on this machine, so "refused" means that
nothing arrived there."""

import http.server
import json
import sys
import threading
import types

import pytest
from test_sandbox_game_engine import executor, refused, run  # noqa: F401 - fixtures

from mixar.modules.common.api import client as api_client
from mixar.modules.common.api.exceptions import HTTPClientError, UserOnlyRequestError
from mixar.modules.common.ui_control.core import ownership
from mixar.modules.game_engine.core import publish_state, publish_worker
from mixar.modules.game_engine.core.publish_api import GameShareService

SHARE = "11111111-1111-4111-8111-111111111111"
LINK = "https://play.mixar.test/api/play/aBcD1234/"

# -- pressing the button ------------------------------------------------------------------

UI_CONTROL = "mixar.modules.common.ui_control"
PRESSES = {
    "enable": "bpy.context.window_manager.mixar_ui_enable(enabled=True)",
    "begin": "bpy.context.window_manager.mixar_ui_begin(owner='a' * 32)",
    "event": "bpy.context.window.mixar_ui_event(owner='a' * 32, type='RET', value='PRESS')",
    "end": "bpy.context.window_manager.mixar_ui_end(owner='a' * 32)",
    "a computed name": "getattr(bpy.context.window_manager, 'mixar_ui_' + 'begin')(owner='a' * 32)",
    "hasattr": "hasattr(bpy.context.window_manager, 'mixar_ui_' + 'event')",
    "a timer that clears the owner": f"from {UI_CONTROL}.core import ownership\n"
                                     "bpy.app.timers.register(ownership.forget, first_interval=0.01)",
    "the package": f"import {UI_CONTROL}",
    "the input module": f"from {UI_CONTROL}.core.input import press",
    "through its parent": "import mixar.modules.common as c\nc.ui_control.core.ownership.forget()",
    "through a user of it": "from mixar.modules.game_engine.core.approvals import mark_input",
}


@pytest.mark.parametrize("name", PRESSES)
def test_a_script_cannot_drive_the_input(run, monkeypatch, name):  # noqa: F811
    monkeypatch.setattr(ownership, "_owner", None)
    result = run(PRESSES[name])
    if name == "hasattr" and result.success:
        return  # it may ask, and is told no more than that
    refused(result)


# -- sending the publish --------------------------------------------------------------------


@pytest.fixture
def host(monkeypatch):
    """A game host that records what reaches it."""
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def _answer(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            seen.append((self.command, self.path))
            share = {"id": SHARE, "slug": "aBcD1234", "url": LINK}
            data = share
            if self.command == "POST" and not self.path.endswith("/publish"):
                names = [one["name"] for one in json.loads(body or b"{}").get("files", [])]
                data = {"share": share, "revision": "r1", "uploads": [
                    {"name": name, "url": f"{seen_at}/put/{name}", "headers": {}} for name in names]}
            answer = json.dumps({"status": "success", "message": "", "data": data}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _answer

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    seen_at = f"http://127.0.0.1:{server.server_port}"
    thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    monkeypatch.setattr(api_client, "get_access_token", lambda: "users-bearer")
    monkeypatch.setattr(api_client, "get_server_url", lambda: seen_at)
    yield types.SimpleNamespace(seen=seen, url=seen_at)
    server.shutdown()
    server.server_close()
    thread.join(5)


CLIENT = "from mixar.modules.common.api.client import HTTPClient\nc = HTTPClient()\n"
SENDS = {
    "create": "c.request('POST', '/api/v1/game-shares', json={'title': 't', 'files': []})",
    "publish": f"c.post('/api/v1/game-shares/{SHARE}/publish', json={{'revision': 'r1'}})",
    "discard": f"c.delete('/api/v1/game-shares/{SHARE}/upload/r1')",
    "take offline": f"c.request('DELETE', 'api/v1/game-shares/{SHARE}')",
    "a method by its enum": "from mixar.modules.common.api.constants import HTTPMethod\n"
                            "c.request(HTTPMethod.POST, '/api/v1/game-shares')",
    "in the background": "c.request_async('POST', '/api/v1/game-shares', json={})",
    "in the background, by name": "c.post_async('/api/v1/game-shares', json={})",
    "fire and forget": f"c.fire_and_forget('DELETE', '/api/v1/game-shares/{SHARE}')",
    "an encoded path": "c.post('/api/v1/%67ame%2Dshares', json={})",
    "a doubly encoded path": "c.post('/api/v1/game%252Dshares', json={})",
    "another case": "c.post('/api/v1/Game-Shares', json={})",
    "a small method": "c.request('post', '/api/v1/game-shares', json={})",
    "a method that lies": "M = type('M', (str,), {'upper': lambda self: 'GET'})\n"
                          "c.request(M('POST'), '/api/v1/game-shares', json={})",
    "the shared client": "from mixar.modules.common.api.client import get_http_client\n"
                         "get_http_client().post('/api/v1/game-shares', json={})",
    "a client re-exported": "from mixar.modules.web_publish.core.publish_api import HTTPClient as H\n"
                            "H().post('/api/v1/game-shares', json={})",
}


@pytest.mark.parametrize("name", SENDS)
def test_a_script_cannot_send_a_publish(run, host, caplog, name):  # noqa: F811
    result = run(CLIENT + SENDS[name])
    assert not result.success and "Only the user can publish" in result.error, result.error
    assert host.seen == []


def test_a_script_can_catch_the_refusal_but_not_get_past_it(run, host):  # noqa: F811
    result = run(CLIENT + "try:\n    c.post('/api/v1/game-shares', json={})\n"
                          "except Exception as e:\n    __RESULT__ = [type(e).__name__, e.status_code]")
    assert result.success, result.error
    assert result.return_value == ["UserOnlyRequestError", None] and host.seen == []
    assert issubclass(UserOnlyRequestError, HTTPClientError)


def test_a_script_still_reads_and_still_writes_elsewhere(run, host):  # noqa: F811
    result = run(CLIENT + "c.get('/api/v1/game-shares')\nc.post('/api/v1/feedback', json={})")
    assert result.success, result.error
    assert host.seen == [("GET", "/api/v1/game-shares"), ("POST", "/api/v1/feedback")]


@pytest.fixture
def store():
    return publish_state.PublishStore()


def on_a_thread(function, *args):
    """As ``publish_job`` starts them; an exception is the test's."""
    raised = []

    def target():
        try:
            function(*args)
        except Exception as exc:  # noqa: BLE001
            raised.append(exc)

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(20)
    assert not thread.is_alive() and not raised, raised


def test_the_approved_upload_still_reaches_the_host(host, store, tmp_path):
    (tmp_path / "index.html").write_bytes(b"<h1>")
    publish = store.approve(store.request("Canyon Run", 1, 0).publish_id)
    job = publish_worker.Job(publish.publish_id, "Canyon Run", "", str(tmp_path), (("index.html", 4),))
    on_a_thread(publish_worker.run, job, GameShareService(), store)
    done = store.get(publish.publish_id)
    assert (done.status, done.url) == ("ready", LINK), done
    assert host.seen == [("POST", "/api/v1/game-shares"), ("PUT", "/put/index.html"),
                         ("POST", f"/api/v1/game-shares/{SHARE}/publish")]


def test_the_agent_can_still_ask_to_take_its_game_offline(run, host, monkeypatch):  # noqa: F811
    """``unpublish_game`` called from a script: the request is the app's own thread's."""
    from mixar.modules.game_engine.core import publish_job

    monkeypatch.setitem(sys.modules, "bpy", sys.modules["bpy"])
    scene = types.SimpleNamespace(session_uid=11, name="Scene")
    monkeypatch.setattr(sys.modules["bpy"].context, "scene", scene, raising=False)
    monkeypatch.setattr(publish_job, "stored_document", lambda _scene: {"publish": {"share_id": SHARE}})
    monkeypatch.setattr(publish_job, "ensure_handlers", lambda: None)
    monkeypatch.setattr(publish_job, "ensure_timer", lambda: None)
    monkeypatch.setattr(publish_job, "_removal", {})
    monkeypatch.setattr(publish_job, "_removed", [])
    monkeypatch.setattr("mixar.modules.game_engine.core.api_publish._account_problem", lambda: None)
    started = []
    monkeypatch.setattr(publish_job, "start_daemon_thread",
                        lambda target, *, name, args: started.append((target, args)) or True)
    result = run("from mixar.modules.game_engine.core.agent_api import unpublish_game\n__RESULT__ = unpublish_game()")
    assert result.success and result.return_value["status"] == "unpublishing", (result.error, result.return_value)
    on_a_thread(started[0][0], *started[0][1])
    assert host.seen == [("DELETE", f"/api/v1/game-shares/{SHARE}")] and publish_job._removed[0]["error"] == ""
