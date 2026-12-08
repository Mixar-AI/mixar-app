# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""A failed local-model download leaves the AI Provider sheet (issue #2027).

"Local models are not supported on this platform" used to reach the user
only as a toast: the open sheet was never rebuilt after the worker failed,
so it kept "Downloading — 0%" and a live Cancel Download. The pump now
rebuilds open dialogs whenever the mirrored state changes, and the managed
status line names the failure for the model it belongs to.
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

import pytest

from mixar.modules.byok.ui.operators import byok_local_ops
from mixar.modules.common.utils import platform_utils
from mixar.modules.local_models.core import catalog, download_flow, runtime

UNSUPPORTED = "Local models are not supported on this platform"


class InlineThread:
    """threading.Thread stand-in that runs the target on start()."""

    def __init__(self, target=None, args=(), kwargs=None, daemon=None, name=None):
        self._target, self._args = target, args

    def start(self):
        self._target(*self._args)


def _wm(**overrides):
    values = dict(
        mixar_local_dl_active=True, mixar_local_dl_label="", mixar_local_dl_pct=0,
        mixar_local_dl_file="", mixar_local_last_error="",
        mixar_local_server_model="", mixar_local_server_state="",
        byok_form_local_model="NONE",
    )
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.fixture
def model_id():
    return catalog.list_models()[0]["id"]


@pytest.fixture
def unsupported_failure(monkeypatch, model_id):
    """Run a real start_download on a platform without a runtime build."""
    monkeypatch.setattr(download_flow.threading, "Thread", InlineThread)
    monkeypatch.setattr(download_flow, "_ensure_pump", lambda: None)
    monkeypatch.setattr(runtime, "runtime_candidates", lambda **_kw: [])
    monkeypatch.setattr(runtime, "model_files_present", lambda _mid: False)
    download_flow._dl.reset()
    ok, err = download_flow.start_download(model_id)
    assert (ok, err) == (True, None)
    yield
    download_flow._dl.reset()


@pytest.fixture
def rebuilds(monkeypatch):
    calls = []
    monkeypatch.setattr(platform_utils, "trigger_ui_redraw", lambda: None)
    monkeypatch.setattr(platform_utils, "refresh_popup_dialogs",
                        lambda: calls.append(1) or 1)
    monkeypatch.setattr(download_flow, "_refresh_toast", lambda: None)
    return calls


def test_unsupported_platform_failure_ends_the_download(unsupported_failure, model_id):
    snap = download_flow.download_snapshot()
    assert snap["active"] is False
    assert snap["model_id"] == model_id
    assert snap["error"] == UNSUPPORTED
    assert download_flow.download_in_progress() is False


def test_terminal_pump_tick_rebuilds_the_open_sheet(
        unsupported_failure, rebuilds, monkeypatch):
    # The sheet last drew while the worker was active.
    wm = _wm(mixar_local_dl_active=True)
    monkeypatch.setattr(download_flow, "wm_or_none", lambda: wm)
    assert download_flow._pump() is None          # terminal tick stops the pump
    assert wm.mixar_local_dl_active is False
    assert wm.mixar_local_last_error == UNSUPPORTED
    assert rebuilds == [1]                        # the dialog re-runs draw()


def test_pump_does_not_rebuild_the_sheet_when_nothing_changed(rebuilds, monkeypatch):
    download_flow._dl.reset()
    download_flow._dl.active = True
    try:
        wm = _wm(mixar_local_dl_active=True)
        monkeypatch.setattr(download_flow, "wm_or_none", lambda: wm)
        assert download_flow._pump() == download_flow._PUMP_INTERVAL_S
        assert rebuilds == []
        download_flow._dl.pct = 7
        download_flow._pump()
        assert rebuilds == [1]
    finally:
        download_flow._dl.reset()
        download_flow._pump_registered = False


def test_sheet_states_why_and_offers_no_cancel(unsupported_failure, model_id, monkeypatch):
    wm = _wm(mixar_local_dl_active=False, mixar_local_last_error=UNSUPPORTED,
             byok_form_local_model=model_id)
    text, icon, is_error = byok_local_ops.managed_status(wm)
    assert (text, icon, is_error) == (UNSUPPORTED, 'ERROR', True)
    assert "Downloading" not in text

    pills = []
    monkeypatch.setattr(byok_local_ops, "_pill",
                        lambda _line, op, _text, *_a: pills.append(op) or SimpleNamespace())
    labels = []
    monkeypatch.setattr(byok_local_ops.S, "label",
                        lambda _row, text, *_a, **_kw: labels.append(text))
    for name in ("row", "dropdown", "sep"):
        monkeypatch.setattr(byok_local_ops.S, name, lambda *_a, **_kw: SimpleNamespace())
    byok_local_ops._draw_managed(SimpleNamespace(), wm)
    assert "mixar_local.cancel_download" not in pills
    assert pills == ["mixar_local.download_model"]   # retry stays available
    assert UNSUPPORTED in labels
    assert not any("Downloading" in label for label in labels)


def test_failure_of_another_model_is_not_shown(unsupported_failure, model_id):
    others = [m["id"] for m in catalog.list_models() if m["id"] != model_id]
    if not others:
        pytest.skip("catalog has a single model")
    wm = _wm(mixar_local_dl_active=False, byok_form_local_model=others[0])
    assert byok_local_ops.managed_status(wm)[0] == "Not downloaded"


def test_next_download_clears_the_reason(unsupported_failure, model_id, monkeypatch):
    monkeypatch.setattr(download_flow.threading, "Thread",
                        lambda **_kw: SimpleNamespace(start=lambda: None))
    ok, _err = download_flow.start_download(model_id)
    assert ok
    assert download_flow.download_snapshot()["error"] == ""
