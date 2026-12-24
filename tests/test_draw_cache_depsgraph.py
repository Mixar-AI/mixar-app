# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Execute the shipped cache sweep against checked graph/iterator doubles.

`DRW_cache_free_old_batches` must skip a depsgraph that is not fully evaluated
(mixar-backend#2027): a scene no window shows keeps a stale graph after a delete
and the object iterator read its freed `id_orig`. Blender 5.3 carries that guard
itself (upstream a3889bb09e4, "Fix #163701: crash during viewport garbage
collector"), and the viewport overlay must leave this sweep unchanged. The
sweep that ships is compiled here; the control is the same function with the
guard removed, which is the code Blender 5.2 shipped.

Dirty graphs deliberately reject iteration before any object is dereferenced.
This is a control-flow regression, not a native lifetime or GPU integration test.
"""
from pathlib import Path
import os
import re
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
REL = Path('source/blender/draw/intern/draw_context.cc')
QUERY_REL = Path('source/blender/depsgraph/intern/depsgraph_query.cc')
OVERLAY = ROOT / 'src' / REL
# A linked worktree (`<checkout>/.worktrees/<name>`) has no submodule checkout of
# its own; read the main checkout's, as `settings.sh` does.
UPSTREAM_ROOTS = (
    *([Path(os.environ['MIXAR_UPSTREAM_DIR'])] if os.environ.get('MIXAR_UPSTREAM_DIR') else []),
    ROOT / 'upstream', ROOT.parents[1] / 'upstream',
)
SIGNATURE = 'void DRW_cache_free_old_batches('
GUARD = re.compile(
    r'[ \t]*if \(!DEG_is_fully_evaluated\(depsgraph\)\) \{\n[ \t]*continue;\n[ \t]*\}\n')


def upstream(rel):
    path = next((root / rel for root in UPSTREAM_ROOTS if (root / rel).exists()), None)
    if path is None:
        pytest.skip(f'upstream checkout required: {rel}')
    return path.read_text()


def function(text, signature):
    start = text.index(signature)
    return text[start:text.index('\n}', start) + 2]


def shipped_sweep():
    """The sweep the build compiles: `src/` is overlaid on top of upstream."""
    text = OVERLAY.read_text() if OVERLAY.exists() else upstream(REL)
    return function(text, SIGNATURE)


def unguarded_sweep():
    sweep, removed = GUARD.subn('', function(upstream(REL), SIGNATURE))
    assert removed == 1, 'the control needs exactly one readiness guard to remove'
    return sweep


@pytest.mark.parametrize('unfixed', [False, True], ids=['fixed', 'unfixed-control'])
def test_sweep_defers_dirty_graphs(tmp_path, unfixed):
    compiler = shutil.which('c++')
    if not compiler:
        pytest.skip('C++ compiler required')
    sweep = unguarded_sweep() if unfixed else shipped_sweep()
    query = function(upstream(QUERY_REL), 'bool DEG_is_fully_evaluated(')
    program = r'''
#include <cassert>
#include <cstdlib>
#include <vector>
namespace blender { namespace draw {} }
struct Tags { bool empty = true; bool is_empty() const { return empty; } };
namespace deg { struct Depsgraph { bool need_update_relations = false; Tags entry_tags; }; }
using Depsgraph = deg::Depsgraph;
struct Object {};
struct ViewLayer { Depsgraph *graph; };
struct Scene { struct { void *next = nullptr; } id; std::vector<ViewLayer> view_layers; };
struct SceneList { Scene *head; Scene *first() const { return head; } };
struct Main { SceneList scenes; };
struct { int vbotimeout = 1, vbocollectrate = 1; } U;
static int now = 100, freed = 0;
double BLI_time_now_seconds() { return now; }
Depsgraph *BKE_scene_get_depsgraph(Scene *, ViewLayer *layer) { return layer->graph; }
QUERY
struct DEGObjectIterSettings { Depsgraph *depsgraph; int flags; };
constexpr int DEG_OBJECT_ITER_FOR_RENDER_ENGINE_FLAGS = 123;
Object *checked_object(DEGObjectIterSettings *settings) {
  assert(settings->flags == DEG_OBJECT_ITER_FOR_RENDER_ENGINE_FLAGS);
  if (!DEG_is_fully_evaluated(settings->depsgraph)) std::exit(86);
  static Object object;
  return &object;
}
#define DEG_OBJECT_ITER_BEGIN(settings, ob) { Object *ob = checked_object(settings);
#define DEG_OBJECT_ITER_END }
void DRW_batch_cache_free_old(Object *, int time) { assert(time == now); ++freed; }
SWEEP
int main() {
  Depsgraph clean, relations, updates;
  relations.need_update_relations = true;
  updates.entry_tags.empty = false;
  Scene first, second;
  first.id.next = &second;
  first.view_layers = {{nullptr}, {&clean}};
  second.view_layers = {{&relations}, {&updates}};
  Main main{{&first}};
  DRW_cache_free_old_batches(&main);
  assert(freed == 1); // A dirty layer cannot prevent another scene's collection.
  DRW_cache_free_old_batches(&main);
  assert(freed == 1); // Existing throttle remains intact.
  relations.need_update_relations = false;
  updates.entry_tags.empty = true;
  ++now;
  DRW_cache_free_old_batches(&main);
  assert(freed == 4); // Deferred graphs rejoin collection after evaluation.
  ++now;
  U.vbotimeout = 0;
  DRW_cache_free_old_batches(&main);
  assert(freed == 4);
}
'''.replace('QUERY', query).replace('SWEEP', sweep)
    source = tmp_path / 'sweep.cc'
    source.write_text(program)
    binary = tmp_path / 'sweep'
    built = subprocess.run([compiler, '-std=c++17', str(source), '-o', str(binary)],
                           capture_output=True, text=True)
    assert built.returncode == 0, built.stderr
    result = subprocess.run([str(binary)], capture_output=True, text=True)
    assert result.returncode == (86 if unfixed else 0), result.stderr


def test_upstream_guard_and_all_unrelated_code_ship_unchanged():
    """A pin change anywhere outside the viewport additions must trigger review."""
    sweep = function(upstream(REL), SIGNATURE)
    guard = GUARD.search(sweep)
    if guard is None:
        pytest.fail(
            'upstream DRW_cache_free_old_batches no longer skips depsgraphs that are not '
            'fully evaluated (mixar-backend#2027): restore the guard in a fenced '
            'draw_context.cc overlay',
            pytrace=False,
        )
    assert guard.start() < sweep.index('DEG_OBJECT_ITER_BEGIN')
    assert shipped_sweep() == sweep
    if OVERLAY.exists():
        source = OVERLAY.read_text()
        for include in ("BLI_task.hh", "WM_stall_monitor.hh", "mesh_extractors/mixar_small_mesh.hh",
                        "mixar_pick.hh", "DNA_scene_types.h", "DNA_node_types.h",
                        "ED_object.hh", "DNA_light_types.h", "DNA_modifier_types.h",
                        "DNA_constraint_types.h", "draw_cache_extract.hh", "mixar_draw_retain.hh"):
            source = source.replace(f'#include "{include}"\n', '', 1)
        source = source.replace('#include "IMB_colormanagement.hh"\n\n', '', 1)
        source = source.replace('#include "mixar_draw_retain.inc"\n\n', '', 1)
        source, count = re.subn(r"^ */\* MIXAR retain begin \*/\n.*?^ */\* MIXAR retain end \*/\n",
                                "", source, flags=re.M | re.S)
        assert count == 6
        source = source.replace("  frame.finish(*this);\n", "", 1)
        source = source.replace("  ++draw_retain::contexts;\n", "", 1)
        for tag in ('candidates', 'scan'):
            start = source.index(f'/* MIXAR grease {tag} begin */')
            end = source.index(f'/* MIXAR grease {tag} end */') + len(f'/* MIXAR grease {tag} end */')
            if tag == 'candidates':
                source = source[:start] + source[end + 2:]
            else:
                original_scan = upstream(REL).split('static bool depsgraph_contains_visible_grease_pencil_geometry(')[1]
                source = source[:start] + original_scan[original_scan.index('bool found ='):original_scan.index('    if (id_eval->id_type()')].rstrip() + source[end:]
        for name in ("select_loop", "depth_loop"):
            source = source.replace(f'  Mixar_StallScope scope("viewport", "{name}");\n', '', 1)
        source = source.replace('    Mixar_StallScope sync_scope("viewport", "pick_sync");\n', '', 1)
        source = source.replace("""  if (BLI_thread_is_main()) {
    Mixar_StallScope scope("viewport", "extract_wait");
    extraction.work_and_wait();
  }
  else {
    extraction.work_and_wait();
  }""", "  extraction.work_and_wait();", 1)
        source = source.replace("""    {
      Mixar_StallScope scope("viewport", "pick_draw");
      draw_ctx.engines_draw_scene();
    }""", "    draw_ctx.engines_draw_scene();", 1)
        source = source.replace('    Mixar_StallScope result_scope("viewport", "pick_result");\n', '', 1)
        for label, expected in (("bounds", 1), ("filter", 1), ("reject", 1)):
            fence = rf"^ */\* MIXAR pick {label} begin \*/\n.*?^ */\* MIXAR pick {label} end \*/\n"
            source, count = re.subn(fence + ("\n" if label == "bounds" else ""), "", source,
                                    flags=re.M | re.S)
            assert count == expected
        start = source.index("      /* MIXAR viewport sync begin */")
        end = source.index("      /* MIXAR viewport sync end */") + len("      /* MIXAR viewport sync end */")
        original = """      foreach_obref_in_scene(draw_ctx, should_draw_object, [&](ObjectRef &ob_ref) {
        drw_engines_cache_populate(ob_ref, duplis, extraction);
      });"""
        assert source[:start] + original + source[end:] == upstream(REL)


def test_subdivision_cache_rebuild_is_inside_mesh_generation():
    """Re-audit epoch coverage if a subdivision rebuild gains another entry point."""
    directory = REL.parent

    def source(name):
        relative = directory / name
        overlay = ROOT / "src" / relative
        return overlay.read_text() if overlay.exists() else upstream(relative)

    subdivision = source("draw_cache_impl_subdivision.cc")
    for name in ("draw_subdiv_cache_free", "draw_subdiv_build_cache",
                 "mesh_batch_cache_ensure_subdiv_cache", "draw_subdiv_create_requested_buffers"):
        assert subdivision.count(name + "(") == 2  # Definition and one internal call.
    build = function(subdivision, "static bool draw_subdiv_build_cache(")
    assert build.index("cache.resolution !=") < build.index("draw_subdiv_cache_free(cache)")
    request = function(subdivision, "static bool draw_subdiv_create_requested_buffers(")
    assert "mesh_batch_cache_ensure_subdiv_cache(batch_cache)" in request
    assert "draw_subdiv_build_cache(" in request
    assert "draw_subdiv_create_requested_buffers(" in function(subdivision, "void DRW_create_subdivision(")

    combined = source("draw_cache_impl_mesh_batches.inc") + source("draw_cache_impl_mesh_create.inc")
    generation = function(combined, "void DRW_mesh_batch_cache_create_requested(")
    epoch = generation.rindex("++draw_retain::batch")
    for operation in ("DRW_create_subdivision(", "mesh_batch_cache_free_subdiv_cache(",
                      "mesh_buffer_cache_create_requested(", "GPU_batch_init("):
        assert epoch < generation.index(operation)
    cache = source("draw_cache_impl_mesh_cache.inc")
    assert "draw_subdiv_cache_free(" in function(cache, "static void mesh_batch_cache_free_subdiv_cache(")
    clear = function(cache, "static void mesh_batch_cache_clear(")
    assert clear.index("++draw_retain::batch") < clear.index("mesh_batch_cache_free_subdiv_cache(")
