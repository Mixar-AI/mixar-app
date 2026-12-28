# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Local (this computer) BYOK provider — functional coverage.

Runs under the standalone suite (bpy mocked): provider dropdown entry,
model-item suffix rules, save-path payloads (managed uses the manifest
api-token + the live server base; the extended base_url/supports_vision
fields are forwarded only when provided), and the Save poll gating.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "src" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from mixar.modules.testing.mock_bpy import install_bpy_mock

install_bpy_mock()

from mixar.modules.byok.core import byok_client, local_provider, model_suggestions, save_events
from mixar.modules.byok.ui.operators import byok_local_ops, byok_ops
from mixar.modules.common.api.response import APIResponse
from mixar.modules.common.api.services.agent_service import AgentService
from mixar.modules.local_models.core import (
    manifest,
    orchestrator,
    runtime,
    server_supervisor,
)


class InlineThread:
    """threading.Thread stand-in that runs the target on start()."""

    def __init__(self, target=None, args=(), kwargs=None, daemon=None, name=None):
        self._target = target
        self._args = args
        self._kwargs = kwargs or {}

    def start(self):
        if self._target:
            self._target(*self._args, **self._kwargs)


# ---------------------------------------------------------------------------
# Provider dropdown
# ---------------------------------------------------------------------------


def test_local_provider_always_offered():
    model_suggestions.clear()
    identifiers = [item[0] for item in model_suggestions.get_provider_items()]
    assert identifiers.count("local") == 1
    assert model_suggestions.is_local("local") is True
    assert model_suggestions.is_local("openrouter") is False


def test_local_provider_not_duplicated_when_catalog_lists_it():
    model_suggestions.populate(
        providers=[("local", "Local (admin label)", "From catalog")],
        models={},
    )
    identifiers = [item[0] for item in model_suggestions.get_provider_items()]
    assert identifiers.count("local") == 1
    model_suggestions.clear()


# ---------------------------------------------------------------------------
# Managed model dropdown suffixes
# ---------------------------------------------------------------------------


def test_build_model_items_suffix_rules():
    rows = [
        {"id": "a", "label": "A", "description": "d", "total_bytes": 2 * 1024**3,
         "downloaded": True, "fit": "fits", "recommended": True},
        {"id": "b", "label": "B", "description": "d", "total_bytes": 1024**3,
         "downloaded": False, "fit": "fits", "recommended": False},
        {"id": "c", "label": "C", "description": "d", "total_bytes": 20 * 1024**3,
         "downloaded": False, "fit": "too_big", "recommended": False},
    ]
    items = local_provider.build_model_items(rows)
    labels = {ident: label for ident, label, _d in items}
    assert labels["a"] == "A (recommended)"
    assert labels["b"] == "B — not downloaded"
    assert labels["c"] == "C — too large for this machine"


# ---------------------------------------------------------------------------
# agent_service / byok_client — extended payload only when provided
# ---------------------------------------------------------------------------


def _capturing_service():
    """AgentService with its HTTP verbs stubbed; captures (method, path, payload).

    BYOK is plain HTTP again: PUT /api/v1/agent/byok, not the `byok.set`
    WebSocket command. Settings must be reachable before the agent socket
    exists — that is the whole reason for the transport.
    """
    captured = {}

    def _put(path, json=None, **kwargs):
        captured.update(method="PUT", path=path, payload=json)
        return APIResponse(success=True, status_code=200, data={
            "status": "success", "message": "",
            "data": {"byok_active": True, "items": []},
        })

    service = AgentService.__new__(AgentService)
    service.put = _put
    return service, captured


def test_save_credentials_all_omits_extended_fields_by_default():
    service, captured = _capturing_service()
    service.save_credentials_all(provider="openai", model="m", api_key="k")
    assert (captured["method"], captured["path"]) == ("PUT", "byok")
    assert "base_url" not in captured["payload"]
    assert "supports_vision" not in captured["payload"]


def test_save_credentials_all_forwards_extended_fields_when_provided():
    service, captured = _capturing_service()
    service.save_credentials_all(
        provider="local", model="qwen3.5-4b", api_key="tok",
        base_url="http://127.0.0.1:11500", supports_vision=True,
    )
    assert captured["payload"]["base_url"] == "http://127.0.0.1:11500"
    assert captured["payload"]["supports_vision"] is True


def test_byok_client_forwards_extended_fields(monkeypatch):
    service, captured = _capturing_service()
    monkeypatch.setattr(byok_client, "get_agent_service", lambda: service)
    # Only the request runs inline. Replacing threading.Thread globally
    # can run the analytics worker loop synchronously and hang this test.
    from mixar.modules.byok.core import save_events
    monkeypatch.setattr(save_events, "report", lambda *args, **kwargs: None)
    monkeypatch.setattr(byok_client, "threading", SimpleNamespace(Thread=InlineThread))
    # No signed-in user here: the device-store write is stubbed so the 200
    # is reported as a success (a failed store write is an error of its own,
    # pinned in tests/test_byok_key_store.py).
    monkeypatch.setattr(byok_client, "_store_local_key", lambda *a: True)
    # The bearer goes out sealed (tests/test_byok_transport_seal.py); the
    # extended fields are what this test reads.
    from mixar.modules.byok.core import transport_seal
    monkeypatch.setattr(transport_seal, "seal", lambda secret: secret)
    done = {}
    monkeypatch.setattr(
        byok_client, "_schedule_on_main",
        lambda callback, *args: done.update(result=args) or callback(*args),
    )

    byok_client.save_credentials(
        provider="local", model="qwen3.5-4b", api_key="tok",
        base_url="http://127.0.0.1:11501", supports_vision=False,
        on_done=lambda *_a: None,
    )
    assert captured["payload"]["base_url"] == "http://127.0.0.1:11501"
    assert captured["payload"]["supports_vision"] is False
    assert done["result"][0] is True  # success reached on_done


# ---------------------------------------------------------------------------
# Managed save path
# ---------------------------------------------------------------------------


def _no_server(monkeypatch, downloaded=True):
    monkeypatch.setattr(server_supervisor, "is_healthy", lambda: False)
    monkeypatch.setattr(server_supervisor, "current", lambda: None)
    monkeypatch.setattr(runtime, "model_files_present", lambda _mid: downloaded)


def test_save_managed_names_the_missing_step(monkeypatch):
    """Prod 2026-10-19: "Start the local model first" was shown even with no
    Start button (not downloaded) and under "Starting…"."""
    refusals = local_provider.MANAGED_REFUSALS
    wm = SimpleNamespace(byok_form_local_model="qwen3.5-4b")

    _no_server(monkeypatch, downloaded=False)
    assert local_provider.save_managed(wm, on_done=lambda *_a: None) == (
        False, refusals["local_not_downloaded"])

    _no_server(monkeypatch, downloaded=True)
    assert local_provider.save_managed(wm, on_done=lambda *_a: None) == (
        False, refusals["local_not_running"])

    wm.mixar_local_server_model, wm.mixar_local_server_state = "qwen3.5-2b", "ready"
    assert local_provider.save_managed(wm, on_done=lambda *_a: None) == (
        False, refusals["local_other_model"])

    wm.mixar_local_server_model, wm.mixar_local_server_state = "qwen3.5-4b", "crashed"
    wm.mixar_local_last_error = "The local AI runtime could not start"
    assert local_provider.save_managed(wm, on_done=lambda *_a: None) == (
        False, "The local AI runtime could not start")
    assert local_provider.refusal_reason(refusals["local_not_running"]) == "local_not_running"


def _capture_timer(monkeypatch):
    import bpy
    timers = []
    monkeypatch.setattr(bpy.app.timers, "register",
                        lambda fn, first_interval=0.0, persistent=False: timers.append(fn))
    return timers


def _serving(monkeypatch, model_id):
    monkeypatch.setattr(server_supervisor, "is_healthy", lambda: True)
    monkeypatch.setattr(server_supervisor, "current", lambda: {
        "model_id": model_id, "port": 11500, "pid": 1, "state": "ready",
        "base_url": "http://127.0.0.1:11500",
    })


def test_save_pressed_while_starting_waits_and_saves_when_ready(monkeypatch):
    _no_server(monkeypatch)
    timers = _capture_timer(monkeypatch)
    saved = {}
    monkeypatch.setattr(local_provider, "_put_managed",
                        lambda current, row, mid, on_done: saved.update(base=current["base_url"], mid=mid))
    wm = SimpleNamespace(byok_form_local_model="qwen3.5-4b",
                         mixar_local_server_model="qwen3.5-4b",
                         mixar_local_server_state="waiting_health")

    assert local_provider.save_managed(wm, on_done=lambda *_a: None) == (True, None)
    assert local_provider.waiting_for_start() and not saved
    assert timers[0]() == local_provider._START_POLL_S  # still starting: poll again

    _serving(monkeypatch, "qwen3.5-4b")
    wm.mixar_local_server_state = "ready"
    assert timers[0]() is None
    assert saved == {"base": "http://127.0.0.1:11500", "mid": "qwen3.5-4b"}
    assert not local_provider.waiting_for_start()


def test_save_waiting_for_start_fails_with_the_servers_reason(monkeypatch):
    _no_server(monkeypatch)
    timers = _capture_timer(monkeypatch)
    done = {}
    wm = SimpleNamespace(byok_form_local_model="qwen3.5-4b",
                         mixar_local_server_model="qwen3.5-4b",
                         mixar_local_server_state="spawning",
                         mixar_local_last_error="")
    local_provider.save_managed(wm, on_done=lambda ok, data, err: done.update(ok=ok, err=err))

    wm.mixar_local_server_state = "failed"
    wm.mixar_local_last_error = "The local AI runtime could not start"
    assert timers[0]() is None
    assert done == {"ok": False, "err": "The local AI runtime could not start"}
    assert not local_provider.waiting_for_start()


def test_save_waiting_for_start_gives_up_after_the_deadline(monkeypatch):
    _no_server(monkeypatch)
    timers = _capture_timer(monkeypatch)
    done = {}
    wm = SimpleNamespace(byok_form_local_model="qwen3.5-4b",
                         mixar_local_server_model="qwen3.5-4b",
                         mixar_local_server_state="waiting_health")
    local_provider.save_managed(wm, on_done=lambda ok, data, err: done.update(ok=ok, err=err))
    clock = local_provider.time.monotonic() + local_provider._START_WAIT_S + 1
    monkeypatch.setattr(local_provider.time, "monotonic", lambda: clock)
    assert timers[0]() is None
    assert done == {"ok": False, "err": local_provider.MANAGED_REFUSALS["local_start_timeout"]}


def test_save_managed_registers_token_base_and_vision(monkeypatch):
    monkeypatch.setattr(server_supervisor, "is_healthy", lambda: True)
    monkeypatch.setattr(server_supervisor, "current", lambda: {
        "model_id": "qwen3.5-4b", "port": 11500, "pid": 1, "state": "ready",
        "base_url": "http://127.0.0.1:11500",
    })
    monkeypatch.setattr(manifest, "get_api_token", lambda: "manifest-token")
    registered = {}
    monkeypatch.setattr(
        manifest, "set_registered",
        lambda base, model, vision: registered.update(
            base=base, model=model, vision=vision),
    )
    monkeypatch.setattr(manifest, "set_active_model_id", lambda _mid: None)
    monkeypatch.setattr(orchestrator, "refresh_approved_bases", lambda: None)

    saved = {}

    def fake_save_credentials(**kwargs):
        saved.update(kwargs)
        kwargs["on_done"](True, {"byok_active": True}, None)

    monkeypatch.setattr(byok_client, "save_credentials", fake_save_credentials)

    finished = {}
    wm = SimpleNamespace(byok_form_local_model="qwen3.5-4b")
    started, err = local_provider.save_managed(
        wm, on_done=lambda ok, data, e: finished.update(ok=ok),
    )

    assert (started, err) == (True, None)
    assert saved["provider"] == "local"
    assert saved["model"] == "qwen3.5-4b"
    assert saved["api_key"] == "manifest-token"
    assert saved["base_url"] == "http://127.0.0.1:11500"
    assert saved["supports_vision"] is True  # qwen3.5-4b is a vision model
    assert registered == {
        "base": "http://127.0.0.1:11500", "model": "qwen3.5-4b", "vision": True,
    }
    assert finished["ok"] is True


def test_a_custom_save_records_the_servers_context_window(monkeypatch):
    """The window read during the save's ping feeds the SAVED recap."""
    import bpy
    from mixar.modules.local_models.core import context_probe
    monkeypatch.setattr(local_provider, "_ping_models_endpoint", lambda _base: None)
    monkeypatch.setattr(context_probe, "context_window", lambda base, model, key: 8192)
    monkeypatch.setattr(byok_client, "_run_worker",
                        lambda name, work, done, failure: done(*work()))
    monkeypatch.setattr(byok_client, "hold", lambda: (lambda: None))
    monkeypatch.setattr(byok_client, "save_credentials",
                        lambda **kw: kw["on_done"](True, {"byok_active": True}, None))
    wm = SimpleNamespace(byok_form_local_custom_base="http://127.0.0.1:11434",
                         byok_form_local_custom_model="gemma4:e4b", byok_form_local_custom_key="")
    finished = {}
    assert local_provider.save_custom_async(
        wm, on_done=lambda ok, data, err: finished.update(ok=ok)) == (True, None)
    assert finished == {"ok": True}
    assert bpy.context.window_manager.byok_local_context_window == 8192


def test_the_saved_recap_warns_about_a_small_local_window():
    from mixar.modules.byok.ui.operators import byok_dialog_ui
    wm = SimpleNamespace(byok_current_provider="local", byok_local_context_window=8192)
    warning = " ".join(byok_dialog_ui._context_warning(wm))
    assert "8,192 tokens" in warning and "32K" in warning and "OLLAMA_CONTEXT_LENGTH" in warning
    for window in (0, 32768, 131072):          # unknown, or big enough
        wm.byok_local_context_window = window
        assert byok_dialog_ui._context_warning(wm) == []
    wm.byok_current_provider, wm.byok_local_context_window = "openai", 8192
    assert byok_dialog_ui._context_warning(wm) == []


def test_save_custom_rejects_non_local_base():
    wm = SimpleNamespace(
        byok_form_local_custom_base="https://api.evil.example",
        byok_form_local_custom_model="m",
        byok_form_local_custom_key="",
    )
    started, err = local_provider.save_custom_async(wm, on_done=lambda *_a: None)
    assert started is False
    assert "local" in err.lower()


# ---------------------------------------------------------------------------
# Save gating + dialog dispatch
#
# Gating deliberately lives in execute(), not poll(): an invalid form
# routes to the ERROR state with an actionable message instead of a
# silently disabled Save button. poll() only guards in-flight requests.
# ---------------------------------------------------------------------------


def _local_context(**extra):
    wm = SimpleNamespace(
        byok_dialog_state="IDLE",
        byok_form_provider="local",
        byok_form_local_mode="MANAGED",
        byok_form_local_model="qwen3.5-4b",
        byok_form_local_custom_base="",
        byok_form_local_custom_model="",
        byok_form_local_custom_key="",
        byok_form_api_key="",
        byok_last_error="",
    )
    for key, value in extra.items():
        setattr(wm, key, value)
    return SimpleNamespace(window_manager=wm), wm


def _events(monkeypatch):
    events = []
    monkeypatch.setattr(save_events, "report",
                        lambda outcome, provider, reason="": events.append((outcome, provider, reason)))
    return events


def test_save_execute_managed_errors_until_server_healthy(monkeypatch):
    context, wm = _local_context()
    _no_server(monkeypatch)
    events = _events(monkeypatch)

    # Save is clickable (poll only guards in-flight requests) and the
    # stopped server routes to ERROR with the step the user is missing.
    assert byok_ops.MIXAR_BYOK_OT_save.poll(context) is True
    assert byok_ops.MIXAR_BYOK_OT_save().execute(context) == {'CANCELLED'}
    assert wm.byok_dialog_state == 'ERROR'
    assert wm.byok_last_error == local_provider.MANAGED_REFUSALS["local_not_running"]
    assert events == [("refused", "local", "local_not_running")]


def test_save_execute_while_starting_shows_saving_not_an_error(monkeypatch):
    context, wm = _local_context(mixar_local_server_model="qwen3.5-4b",
                                 mixar_local_server_state="waiting_health")
    _no_server(monkeypatch)
    _capture_timer(monkeypatch)
    events = _events(monkeypatch)
    assert byok_ops.MIXAR_BYOK_OT_save().execute(context) == {'FINISHED'}
    assert wm.byok_dialog_state == 'SAVING' and wm.byok_last_error == ""
    assert events == []  # the outcome is reported when the wait ends


def test_save_events_report_refusal_reasons(monkeypatch):
    events = _events(monkeypatch)
    context, wm = _local_context(byok_form_provider="openai", byok_form_model="gpt-6-astra")
    monkeypatch.setattr(byok_ops.model_suggestions, "is_valid_model", lambda *_a: True)
    assert byok_ops.MIXAR_BYOK_OT_save().execute(context) == {'CANCELLED'}
    assert events[-1] == ("refused", "openai", "key_missing")

    wm.byok_dialog_state, wm.byok_form_provider = "IDLE", "NONE"
    byok_ops.MIXAR_BYOK_OT_save().execute(context)
    assert events[-1] == ("refused", "NONE", "provider_missing")


def test_every_save_request_reports_how_it_ended(monkeypatch):
    """byok_client.save_credentials wraps each request's callback (all paths)."""
    events = _events(monkeypatch)
    seen = []
    done = save_events.reporting(lambda *args: seen.append(args), "openai")
    done(True, {"byok_active": True}, None)
    done(False, None, "API key rejected: OpenAI rejected the API key.")
    done(False, {"byok_active": True}, "Saved, but this device could not store the key.")
    assert [e[0::2] for e in events] == [("saved", ""), ("failed", "request_failed"),
                                         ("failed", "device_store")]
    assert len(seen) == 3                     # the caller's callback still runs every time


def test_a_waited_local_save_that_fails_reports_it(monkeypatch):
    events = _events(monkeypatch)
    _no_server(monkeypatch)
    timers = _capture_timer(monkeypatch)
    wm = SimpleNamespace(byok_form_local_model="qwen3.5-4b", mixar_local_server_model="qwen3.5-4b",
                         mixar_local_server_state="spawning", mixar_local_last_error="")
    local_provider.save_managed(wm, on_done=lambda *_a: None)
    wm.mixar_local_server_state = "stopped"
    timers[0]()
    assert events == [("failed", "local", "local_stopped")]


def test_save_execute_custom_requires_base_and_model():
    context, wm = _local_context(byok_form_local_mode="CUSTOM")
    assert byok_ops.MIXAR_BYOK_OT_save().execute(context) == {'CANCELLED'}
    assert wm.byok_dialog_state == 'ERROR'
    assert "Base URL and model" in wm.byok_last_error


def test_save_poll_blocks_while_request_in_flight():
    for busy in ('SAVING', 'REMOVING'):
        context, _wm = _local_context(byok_dialog_state=busy)
        assert byok_ops.MIXAR_BYOK_OT_save.poll(context) is False
        assert byok_ops.MIXAR_BYOK_OT_save().execute(context) == {'CANCELLED'}


def test_save_execute_dispatches_local(monkeypatch):
    context, wm = _local_context(byok_form_local_mode="CUSTOM")
    wm.byok_form_local_custom_base = "http://127.0.0.1:11434"
    wm.byok_form_local_custom_model = "qwen3:4b"
    calls = {}
    monkeypatch.setattr(
        byok_local_ops.local_provider, "save_custom_async",
        lambda _wm, on_done: calls.update(on_done=on_done) or (True, None),
    )
    result = byok_ops.MIXAR_BYOK_OT_save().execute(context)
    assert result == {'FINISHED'}
    assert wm.byok_dialog_state == 'SAVING'
    assert callable(calls["on_done"])


# ---------------------------------------------------------------------------
# Orchestrator helpers
# ---------------------------------------------------------------------------


def test_is_managed_registration():
    assert orchestrator.is_managed_registration({
        "base_url": "http://127.0.0.1:11500", "model_id": "qwen3.5-4b",
        "supports_vision": True,
    }) is True
    # Custom server (not a catalog model on our loopback base).
    assert orchestrator.is_managed_registration({
        "base_url": "http://127.0.0.1:11434", "model_id": "qwen3:4b-ollama",
        "supports_vision": False,
    }) is False
    assert orchestrator.is_managed_registration(None) is False
