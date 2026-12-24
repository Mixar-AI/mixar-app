# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compile the production component lifecycle and pin UI/cache work boundaries."""
import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest


B = Path(__file__).resolve().parents[1] / "src/source/blender"


def function(source, signature):
    start = source.index(signature)
    return source[start:source.index("\n}", start) + 2]


def test_component_map_allocations_and_lifetime(tmp_path):
    cc = (B / "depsgraph/intern/node/deg_node_component.cc").read_text()
    methods = "\n".join(function(cc, f"{prefix}ComponentNode::{signature}") for prefix, signature in (
        ("", "ComponentNode()"), ("", "~ComponentNode()"),
        ("OperationNode *", "find_operation(OperationIDKey"),
        ("OperationNode *", "find_operation(OperationCode"),
        ("OperationNode *", "add_operation("), ("void ", "clear_operations("),
        ("OperationNode *", "get_entry_operation("),
        ("OperationNode *", "get_exit_operation("),
        ("void ", "finalize_build("),
    ))
    relations = (B / 'depsgraph/intern/builder/deg_builder_relations.cc').read_text()
    assert relations.index("OperationNode *op_entry = comp_node->get_entry_operation();") < (
        relations.index("if (!comp_node->operations_map)")) < relations.index(
            "comp_node->operations_map->values()")
    compiler = shutil.which("cl") or shutil.which("clang++") or shutil.which("g++")
    if not compiler:
        pytest.skip("No standalone C++ compiler")
    binary = tmp_path / "component.exe"
    harness = tmp_path / "component.cc"
    harness.write_text((Path(__file__).parent / 'native/component_lifetime.cc').read_text()
                       .replace('// PRODUCTION_METHODS', methods))
    if Path(compiler).stem.lower() == 'cl':
        args = ["/nologo", "/EHsc", "/std:c++17", str(harness), f"/Fe:{binary}"]
    else:
        args = ["-std=c++17", str(harness), "-o", str(binary)]
    subprocess.run([compiler, *args], cwd=tmp_path, check=True)
    subprocess.run([str(binary)], cwd=tmp_path, check=True)


def test_full_clear_does_not_probe_discarded_buffers():
    cache = (B / 'draw/intern/draw_cache_impl_mesh_cache.inc').read_text()
    full = function(cache, 'static void mesh_batch_cache_clear(')
    assert 'mesh_buffer_cache_clear(mbc)' in full and full.count('GPU_BATCH_DISCARD_SAFE') == 2
    assert 'mesh_batch_cache_discard_' not in full
    assert full.count('GPU_ray_tracing_blas_discard') == 1
    assert full.index('GPU_ray_tracing_blas_discard') < full.index('mesh_batch_cache_free_subdiv_cache')
    assert 'mesh_batch_cache_discard_uvedit(cache);' in function(cache, 'void DRW_mesh_batch_cache_dirty_tag(')


def test_sync_once_and_reuse_stable_properties_paths():
    ol = B / "editors/space_outliner"
    source = (ol / "outliner_sync_from_scene.inc").read_text()
    per_object = function(source, "static void outliner_select_sync_from_object(")
    assert "BKE_view_layer_synced_ensure" not in per_object
    sync = function(source, "bool outliner_sync_selection(")
    assert sync.index("BKE_view_layer_synced_ensure") < sync.index("outliner_sync_selection_to_outliner(")
    assert "mixar_highlight_rows(" in (ol / "outliner_draw_highlights.inc").read_text()
    props = (B / "editors/space_buttons/space_buttons_layout.inc").read_text()
    assert "buttons_context_compute" not in function(props, 'static void buttons_main_region_layout_properties(')
    layout = function(props, 'static void buttons_main_region_layout(')
    assert layout.index('buttons_context_compute') < layout.index('buttons_apply_filter')
    assert layout.index('computed_tab != sbuts->mainb') < layout.rindex('buttons_context_compute')


def test_picking_fallbacks_do_not_force_bounds_or_touch_partial_graphs():
    draw = (B / "draw/intern/draw_context.cc").read_text()
    helper = function(draw, "static bool mixar_skip_pick_mesh(")
    for fallback in ('ref.is_dupli()', 'ob.modifiers', 'ob.particlesystem', 'ob.runtime->sculpt_session',
                     'mesh.runtime->edit_mesh', 'subsurf_runtime_data', 'OB_AXIS', 'OB_BOUNDBOX'):
        assert fallback in helper
    assert helper.index('bounds_cache.is_cached()') < helper.index('mesh.bounds_min_max()')
    assert 'bounds_cache.data()' not in helper
    assert 'mixar_skip_pick_mesh' not in function(draw, 'void DRW_draw_depth_loop(')
    loop = function(draw, 'void DRW_draw_select_loop(')
    assert loop.index('DEG_is_fully_evaluated') < loop.index('mixar_skip_pick_mesh')
    assert 'object_mode == OB_MODE_OBJECT' in loop
    assert loop.index('mixar_skip_pick_mesh') < loop.rindex('drw_engines_cache_populate')
    assert '!do_material_sub_selection' in function(draw, 'void DRW_draw_select_loop(')

def test_outliner_uses_layout_extents_and_no_object_mode_button_walk():
    directory = B / "editors/space_outliner"
    buttons = (directory / "outliner_draw_buttons.inc").read_text()
    mode = function(buttons, "static void outliner_draw_mode_column(")
    assert mode.index("mode == OB_MODE_OBJECT") < mode.index("tree_iterator::all_open")
    assert mode.index("outliner_is_element_in_view") < mode.index("outliner_draw_mode_column_toggle")
    drawing = (directory / "outliner_draw_highlights.inc").read_text()
    assert "outliner_tree_dimensions(" not in function(drawing, "void draw_outliner(")
    assert "height = first_y - starty;" in drawing
    for name in ("icons", "elements"):
        assert "width = std::max(width, int(te->xend))" in (
            directory / f"outliner_draw_{name}.inc").read_text()


def test_only_libraries_and_override_displays_can_provide_tree_warnings():
    # Review the local View Layer shortcut when a pin adds another provider.
    folder = Path("source/blender/editors/space_outliner/tree")
    root = B.parents[2]
    upstream = Path(os.environ.get("MIXAR_UPSTREAM_DIR") or root / "upstream")
    if not (upstream / folder).is_dir():
        pytest.skip("requires upstream Outliner tree")
    files = {p.name: p for base in (upstream, root / "src") for p in (base / folder).glob("*.cc")}
    providers = set()
    for source in files.values():
        providers.update(re.findall(r"(\w+)::get_warning\(\) const", source.read_text()))
    assert providers == {"AbstractTreeElement", "TreeElementIDLibrary", "TreeElementOverridesBase",
                         "TreeElementOverridesProperty"}
    assert 'return "";' in function(files["tree_element.cc"].read_text(),
                                    'StringRefNull AbstractTreeElement::get_warning(')
    drawing = (B / "editors/space_outliner/outliner_draw_highlights.inc").read_text()
    assert "mainvar->libraries.is_empty()" in drawing
    assert "!local_view_layer && outliner_has_element_warnings" in drawing
