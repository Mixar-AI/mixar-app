# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""No game is exported beside a running render, whoever asks: an export edits
what the render's thread is reading. The render state is the real coordinator's."""

import importlib.util
import sys
import types
from pathlib import Path

import pytest
from test_preview_api import world  # noqa: F401 - fixture

from mixar.modules.common.render_coordinator import core as render_slot
from mixar.modules.game_engine.core import api_preview
from mixar.modules.space_mixie_chat.core import render_gate

OPS = Path(api_preview.__file__).parents[1] / "ui" / "operators" / "game_play_ops.py"
REAL_BUSY = render_slot.busy


@pytest.fixture
def jobs(world, monkeypatch):  # noqa: F811
    """Blender's running jobs, by name."""
    running = set()
    monkeypatch.setattr(render_slot, "busy", REAL_BUSY)
    monkeypatch.setattr(render_slot, "_active", None)
    monkeypatch.setattr(render_slot, "bpy", types.SimpleNamespace(app=types.SimpleNamespace(
        is_job_running=lambda job: job in running, handlers=types.SimpleNamespace(load_pre=[]))))
    return running


@pytest.fixture
def play(monkeypatch):
    """The Play button's operator, its real code."""
    spec = importlib.util.spec_from_file_location("play_under_test", OPS)
    module = importlib.util.module_from_spec(spec)
    with monkeypatch.context() as while_it_loads:
        while_it_loads.setitem(sys.modules, "bpy", types.SimpleNamespace(types=types.SimpleNamespace(Operator=object)))
        spec.loader.exec_module(module)
    cursor = []
    window = types.SimpleNamespace(cursor_modal_set=cursor.append, cursor_modal_restore=cursor.clear)

    def press(scene=None):
        operator, said = module.MIXAR_OT_game_play(), []
        operator.report = lambda kind, text: said.append((*kind, text))
        result = operator.execute(types.SimpleNamespace(window=window, scene=scene))
        assert cursor == [], "the cursor is given back"
        return result, said

    return press


@pytest.mark.parametrize("job", ["RENDER", "OBJECT_BAKE", "COMPOSITE"])
def test_play_waits_for_what_the_executor_waits_for(world, jobs, play, job):  # noqa: F811
    jobs.add(job)
    assert render_gate.refusal("preview_game")["error_type"] == "render_in_progress", "the agent's own lane"
    result, ((kind, said),) = play()
    assert result == {"CANCELLED"} and kind == "WARNING" and "rendering or baking" in said
    assert world.build.calls == 0 and world.bpy.opened == [], "nothing was exported or opened"
    answer = api_preview.start_playtest([{"seconds": 1}])
    assert (answer["ok"], answer["error_code"]) == (False, "render_in_progress") and world.build.calls == 0
    jobs.clear()
    assert play()[0] == {"FINISHED"} and world.build.calls == 1 and len(world.bpy.opened) == 1


def test_play_waits_for_a_render_that_is_being_collected(world, jobs, play):  # noqa: F811
    reservation = render_slot.acquire("scene-render:image:1")
    assert play()[0] == {"CANCELLED"} and world.build.calls == 0
    assert reservation is not None
