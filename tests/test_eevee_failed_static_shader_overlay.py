# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pins the `MIXAR-2323` hunks in EEVEE's shader module and instance (mixar-backend#2323).

`StaticShader::is_ready()` is also true after a failed compilation, and `get()` then
returns null. `ShaderModule::static_shaders_load` counted such a group as loaded, so
`Instance::init` reached `request_specializations`, which read the null shader's default
constants (read of 0x18, the reported crash). A group with a failed shader is now "not
loaded" and listed by `static_shaders_failed()`; the instance reports it instead of
waiting for a compilation that will never finish. A QA hook (event simulation and
`debug_value == 2323`) makes `static_shader_get` return null for one deferred shader.

Delete the overlays once upstream tells a failed static shader from a loaded one."""

import difflib
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EEVEE = "source/blender/draw/engines/eevee"
MIXAR_SPDX = " * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited"
MESSAGE = '"Failed to compile EEVEE engine shaders"'


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _overlay(name: str) -> str:
    return _read(ROOT / "src" / EEVEE / name)


def _function(text: str, signature: str) -> str:
    start = text.index(signature)
    return text[start:text.index("\n}\n", start) + 3]


def test_failed_shader_keeps_its_group_unloaded():
    load = _function(_overlay("eevee_shader.cc"), "ShaderGroups ShaderModule::static_shaders_load(")
    check = load.index("if (shaders_[shader].is_ready() && static_shader_get(shader) == nullptr) {")
    # After the upstream branches of the same loop iteration, before the group is marked ready.
    assert load.index("shaders_[shader].ensure_compile_async();") < check
    failed = load[check:load.index("if (all_loaded) {")]
    assert "any_failed = true;" in failed and "all_loaded = false;" in failed
    assert "SET_FLAG_FROM_TEST(failed_groups_, any_failed, bit);" in failed
    # The check must not block on a shader that is still compiling.
    assert "is_ready() &&" in load[check:check + 40]


def test_failed_groups_are_read_under_the_module_mutex():
    header = _overlay("eevee_shader.hh")
    assert "ShaderGroups failed_groups_ = ShaderGroups::NONE;" in header
    getter = header[header.index("ShaderGroups static_shaders_failed()"):]
    assert re.match(r"ShaderGroups static_shaders_failed\(\)\s+\{\s+std::lock_guard lock\(mutex_\);\s+"
                    r"return failed_groups_;", getter)


def test_specializations_still_only_run_for_a_loaded_deferred_group():
    init = _function(_overlay("eevee_instance.cc"), "void Instance::init(const int2 &output_res,")
    gate = init.index("if (loaded_shaders & DEFERRED_LIGHTING_SHADERS) {")
    assert gate < init.index("shaders.request_specializations(")


def test_qa_hook_needs_event_simulation_and_only_fails_one_shader():
    get = _function(_overlay("eevee_shader.cc"), "gpu::Shader *ShaderModule::static_shader_get(")
    assert re.search(r"if \(\(G\.f & G_FLAG_EVENT_SIMULATE\) && G\.debug_value == 2323 &&\s+"
                     r"shader_type == DEFERRED_LIGHT_SINGLE\)\s+\{\s+return nullptr;", get)
    assert get.index("return nullptr;") < get.index("return shaders_[shader_type].get();")


def test_viewport_reports_the_failure_and_stops_asking_for_redraws():
    draw = _function(_overlay("eevee_instance.cc"), "void Instance::draw_viewport()")
    skipped = draw[:draw.index("render_sample();")]
    assert re.search(r"const bool shaders_failed = bool\(shaders\.static_shaders_failed\(\) & "
                     r"needed_shaders\);\s+if \(shaders_failed\) \{\s+info_append_i18n\(" +
                     re.escape(MESSAGE), skipped)
    compiling = skipped.index('info_append_i18n("Compiling EEVEE engine shaders");')
    guard = skipped.rindex("if (", 0, compiling)
    assert skipped[guard:compiling].startswith("if (!shaders_failed && ")
    assert skipped.index("DRW_viewport_request_redraw();") > compiling


def test_render_ends_with_an_error_report():
    frame = _function(_overlay("eevee_instance.cc"), "void Instance::render_frame(")
    skipped = frame[frame.index("if (skip_render_) {"):frame.index("DebugScope debug_scope(")]
    assert re.search(r"if \(shaders\.static_shaders_failed\(\) & needed_shaders\) \{\s+"
                     r"info_append_i18n\(" + re.escape(MESSAGE) + r"\);\s+"
                     r"RE_engine_report\(engine, RPT_ERROR, RPT_\(" + re.escape(MESSAGE) + r"\)\);",
                     skipped)
    assert "return;" in skipped


def test_light_bake_stops_on_failed_shaders():
    bake = _function(_overlay("eevee_instance.cc"), "void Instance::init_light_bake(")
    wait = bake.index("shaders.static_shaders_wait_ready(needed_shaders);")
    assert re.search(r"if \(shaders\.static_shaders_failed\(\) & needed_shaders\) \{\s+"
                     r"skip_render_ = true;", bake[wait:])


@pytest.mark.parametrize("name", ["eevee_shader.cc", "eevee_shader.hh"])
def test_overlay_differs_from_upstream_only_inside_marked_hunks(name):
    rel = f"{EEVEE}/{name}"
    upstream = next((p for p in (ROOT / "upstream" / rel, ROOT.parents[1] / "upstream" / rel,
                                 ROOT.parent / "mixar-texture-painting" / "upstream" / rel,
                                 ROOT.parents[1] / "mixar-texture-painting" / "upstream" / rel)
                     if p.exists()), None)
    if upstream is None:
        pytest.skip("upstream submodule not checked out")
    ov = [l for l in _overlay(name).split("\n") if l != MIXAR_SPDX]
    fenced, depth = set(), 0
    for i, line in enumerate(ov):
        if "/* MIXAR-2323 begin */" in line:
            depth += 1
        if depth:
            fenced.add(i)
        if "/* MIXAR-2323 end */" in line:
            depth -= 1
    assert depth == 0, "unbalanced MIXAR-2323 fence"
    up = _read(upstream).split("\n")
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, up, ov, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        assert not set(up[i1:i2]) - {""}, "an upstream line was changed or removed"
        assert all(j in fenced or not ov[j].strip() for j in range(j1, j2)), (
            f"lines {j1 + 1}-{j2} of {name} differ from upstream outside a MIXAR-2323 fence")
