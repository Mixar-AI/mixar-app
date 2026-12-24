# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Check the renderer's original-ID semantics and the layer cache lifetime contract."""

from pathlib import Path
import subprocess

SRC = Path(__file__).resolve().parents[2] / "src/source/blender"


def test_editor_and_layer_guards(tmp_path):
    render = (SRC / "editors/render/render_update.cc").read_text()
    start = render.index("static void scene_changed(")
    handlers = render[start:render.index("\n}", render.index("void ED_render_id_flush_update(", start)) + 2]
    flush = (SRC / "depsgraph/intern/eval/deg_eval_flush.cc").read_text()
    guard = flush[flush.index("bool layer_editor_noop("):flush.index("void flush_editors_id_update(")]
    layer = (SRC / "blenkernel/BKE_layer.hh").read_text()
    mutex = layer[layer.index("  struct BaseArrayMutex"):layer.index(" object_bases_array_mutex;")]
    source = tmp_path / "editor.cc"
    source.write_text(r"""
#include <atomic>
#include <cassert>
#include <cstdint>
using uint = unsigned;
enum {
  ID_OB, ID_SCE, ID_NT, ID_MA, ID_TE, ID_WO, ID_LA, ID_IM, ID_BR, ID_AC, NTREE_COMPOSIT,
  OB_MODE_TEXTURE_PAINT = 4,
  ID_RECALC_SELECT = 512, ID_RECALC_BASE_FLAGS = 1024, ID_RECALC_FRAME_CHANGE = 2,
  ID_RECALC_AUDIO_FPS = 4, ID_RECALC_AUDIO_VOLUME = 8, ID_RECALC_AUDIO_MUTE = 16,
  ID_RECALC_AUDIO_LISTENER = 32, ID_RECALC_AUDIO = 64, ID_RECALC_SEQUENCER_STRIPS = 128
};
struct ID {
  int type;
  uint recalc = 0;
  void *next = nullptr;
  int id_type() const {return type;}
};
struct IDNode {int id_type; ID *id_orig, *id_cow;};
struct Object { ID id{ID_OB}; int mode = 0; };
struct Action {ID id;};
struct AnimData { Action *action; };
struct Scene { ID id{ID_SCE}; AnimData *adt = nullptr; };
struct Main {
  struct { Object *obj; Object *first(){return obj;} } objects;
};
struct DEGEditorUpdateContext {Main *bmain; Scene *scene;};
struct bNodeTree { int type; };
struct Brush {};
struct Editing {};
using Material=int; using Tex=int; using World=int; using Light=int; using Image=int;
template<class T> T id_cast(ID *id) {return reinterpret_cast<T>(id);}
int paint, check, invalidations;
bool BLI_thread_is_main(){return true;}
void BKE_texpaint_slots_refresh_object(Scene *,Object *){++paint;}
void ED_paint_proj_mesh_data_check(Scene &,Object &,...){++check;}
void BKE_brush_tag_unsaved_changes(Brush *){}
void material_changed(Main *, Material *){}
void texture_changed(Main *, Tex *){}
void world_changed(Main *, World *){}
void lamp_changed(Main *, Light *){}
void image_changed(Main *, Image *){}
namespace seq {
enum class CacheCleanup {FinalAndIntra};
void relations_invalidate_scene_strips(Main *,Scene *){++invalidations;}
Editing *editing_get(Scene *){return nullptr;}
bool animation_keyframes_exist(Scene *){return false;}
void prefetch_stop(Scene *){}
void cache_cleanup(Scene *,CacheCleanup){}
void relations_invalidate_generator_strips(Scene *){}
void relations_invalidate_compositor_users(Main *, const bNodeTree *){}
}
struct CacheMutex { void tag_dirty() {} };
""" + mutex + ";\n" + handlers + "\n" + guard + r"""
int main() {
  BaseArrayMutex first;
  auto epoch = first.generation.load();
  first.tag_dirty();
  assert(first.generation != epoch);
  epoch = first.generation;
  BaseArrayMutex second;
  assert(second.generation != epoch);
  Object a, b;
  a.id.next = &b;
  b.mode = OB_MODE_TEXTURE_PAINT;
  Main main{{&a}};
  Scene scene;
  DEGEditorUpdateContext ctx{&main, &scene};
  for (unsigned flags=0; flags<4096; ++flags) {
    a.id.recalc = scene.id.recalc = flags;
    invalidations = check = paint = 0;
    ID eval{ID_OB};
    IDNode ob{ID_OB, &a.id, &eval}, sc{ID_SCE, &scene.id, &scene.id};
    assert(!layer_editor_noop(&sc));
    ED_render_id_flush_update(&ctx, &a.id);
    const int stock = invalidations;
    if (flags == ID_RECALC_BASE_FLAGS) assert(stock == 1);
    invalidations = 0;
    assert(layer_editor_noop(&ob) == (flags == 0 || flags == ID_RECALC_SELECT));
    if (!layer_editor_noop(&ob)) ED_render_id_flush_update(&ctx, &a.id);
    assert(invalidations == stock && !paint && !check);
    eval.recalc = ID_RECALC_BASE_FLAGS;
    assert(!layer_editor_noop(&ob));
    ED_render_id_flush_update(&ctx, &scene.id);
    assert(paint == 1 && check == 1);
    assert(invalidations == stock + bool(flags & ID_RECALC_SEQUENCER_STRIPS));
  }
}
""")
    binary = tmp_path / "editor"
    subprocess.run(["c++", "-std=c++20", source, "-o", binary], check=True)
    subprocess.run([binary], check=True)


def test_live_base_mutations_and_selection_sources():
    """Recheck the live edit boundaries and replay inventory on an upstream change."""
    import re
    import shutil
    import pytest

    root = SRC.parents[2]
    roots = [root]
    if (root / ".git").is_file() and shutil.which("git"):
        common = subprocess.check_output(
            ["git", "rev-parse", "--git-common-dir"], cwd=root, text=True).strip()
        roots.append((root / common).resolve().parent)
    upstream = next((r / "upstream" for r in roots if (r / "upstream/source/blender").is_dir()), None)
    if not upstream:
        pytest.skip("requires pinned Blender source")

    def source(path):
        overlay = SRC / path
        file = overlay if overlay.exists() else upstream / "source/blender" / path
        # An overlay may be split into sibling .inc files.
        return re.sub(r'#include "([^"/]+\.inc)"',
                      lambda m: (file.parent / m[1]).read_text(), file.read_text())

    layer = source("blenkernel/intern/layer.cc")
    sync = layer.split("bool BKE_layer_collection_sync(", 1)[1].split("\n}", 1)[0]
    remap = layer.split("bool BKE_main_collection_sync_remap(", 1)[1].split("\n}", 1)[0]
    dirty = "object_bases_array_mutex.tag_dirty()"
    assert sync.index(dirty) < sync.index("layer_collection_sync(view_layer,")
    assert sync.index(dirty) < sync.index("view_layer->object_bases = new_object_bases")
    fix = "view_layer_bases_hash_create(&view_layer, true)"
    assert layer.count(fix) == 1 and remap.index(dirty) < remap.index(fix)
    assert layer.count("BLI_freelinkN(&view_layer->object_bases") == 2  # Remap and file read.
    assert layer.count("BLI_remlink(&view_layer->object_bases") == 1

    rna = source("makesrna/intern/rna_layer.cc")
    setter = rna.split("void rna_LayerObjects_active_object_set(", 1)[1].split("\n}", 1)[0]
    assert re.findall(r"view_layer->(\w+)\s*=", setter) == ["basact", "basact"]
    assert "base_select(" not in setter
    selection = source("editors/object/object_select.cc")
    base = selection.split("void base_select(", 1)[1].split("\n}", 1)[0]
    assert "base->flag |= BASE_SELECTED" in base and "base->flag &= ~BASE_SELECTED" in base
    assert "BKE_scene_object_base_flag_sync_from_base(base)" in base
    registered = set(re.findall(r'ot->idname = "OBJECT_OT_(select_\w+)"', selection))
    scripts = (upstream / "scripts/startup/bl_operators/object.py").read_text()
    registered.update(re.findall(r'bl_idname = "object\.(select_\w+)"', scripts))
    cases = (root / "tests/qa/sparse_eval_cases.py").read_text()
    assert registered == set(re.findall(r'run\("(select_\w+)"', cases))
