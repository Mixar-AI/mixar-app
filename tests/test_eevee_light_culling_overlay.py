# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
from pathlib import Path

SOURCE = (Path(__file__).resolve().parents[1] /
          "src/source/blender/draw/engines/eevee/eevee_instance.cc").read_text(encoding="utf8")


def test_failed_program_stops_sync_before_named_bindings():
    begin = SOURCE.split("void Instance::begin_sync()", 1)[1].split("\n}", 1)[0]
    guard = begin[:begin.index("lights.begin_sync();")]
    for stage in ("SELECT", "SORT", "ZBIN", "TILE"):
        assert "LIGHT_CULLING_" + stage in guard
    assert "LIGHT_SHADOW_SETUP" in guard
    assert guard.index("static_shader_get(type)") < guard.index("if (!shader)")
    failure = guard.split("if (!shader)", 1)[1]
    assert failure.index("skip_render_ = true;") < failure.index("return;")
    end = SOURCE.split("void Instance::end_sync()", 1)[1]
    assert end.index("if (skip_render_)") < end.index("lights.end_sync();")
    frame = SOURCE.split("void Instance::render_frame(", 1)[1]
    error = frame.split("this->render_sample();", 1)[1].split("return;", 1)[0]
    assert "RE_engine_report(engine, RPT_ERROR" in error


def test_shader_fault_is_scoped_and_one_shot():
    gate = "if (G.background && (G.f & G_FLAG_EVENT_SIMULATE) && G.debug_value == 2314)"
    fault = SOURCE.split(gate, 1)[1].split("if (!shader)", 1)[0]
    assert fault.index("G.debug_value = 0;") < fault.index("shader = nullptr;")
