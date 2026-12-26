# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The camera pump must run again when the user pairs a phone after File > Open."""

from types import SimpleNamespace as NS

import bpy
import pytest

from mixar.modules.virtual_camera.core import runtime as runtime_module


class _Timers:
    """bpy.app.timers, including Blender dropping non-persistent ones on a file load."""

    def __init__(self):
        self.live = []

    def register(self, function, first_interval=0, persistent=False):
        self.live.append((function, persistent))

    def tick(self):
        self.live = [entry for entry in self.live if entry[0]() is not None]

    def load_file(self):
        self.live = [entry for entry in self.live if entry[1]]


class _Server:
    def __init__(self):
        self.state = NS(running=False, phone_connected=False)
        self.session = object()

    def start(self):
        self.state.running = True
        return True

    def stop(self):
        self.state.running = self.state.phone_connected = False

    def send_stream_frame(self, payload):
        pass


@pytest.fixture
def timers(monkeypatch):
    fake = _Timers()
    server = _Server()
    monkeypatch.setattr(bpy.app, "timers", fake)
    monkeypatch.setattr(runtime_module, "get_server", lambda: server)
    monkeypatch.setattr(runtime_module, "wm_mirror", NS(sync=lambda r: False, clear=lambda: None))
    monkeypatch.setattr(runtime_module, "find_view3d", lambda: None)
    monkeypatch.setattr(runtime_module, "_runtime", None)
    yield fake
    runtime_module.shutdown()


@pytest.mark.parametrize("ticks_after_load", [0, 1])
def test_pump_runs_after_a_file_load(timers, ticks_after_load):
    runtime = runtime_module.get_runtime()
    assert runtime.start()
    runtime_module.shutdown()  # what the load_pre handler does
    timers.load_file()
    for _ in range(ticks_after_load):
        timers.tick()

    assert runtime.start()
    assert len(timers.live) == 1
    timers.tick()
    assert len(timers.live) == 1


def test_pump_ends_itself_when_stopped(timers):
    runtime = runtime_module.get_runtime()
    runtime.start()
    runtime_module.shutdown(remove_handler=True)  # unregister
    timers.tick()
    assert timers.live == []
