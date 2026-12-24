# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Count work in production setup, Outliner and idle branches."""
from pathlib import Path
import os
import shutil
import subprocess
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
B = ROOT / 'src/source/blender'


def function(path, signature):
    source = path.read_text()
    start = source.index(signature)
    return source[start:source.index('\n}', start) + 2]


def execute(tmp_path, source):
    cc = shutil.which('cl') or shutil.which('clang++') or shutil.which('g++')
    if not cc:
        pytest.skip('requires a C++ compiler')
    binary = tmp_path / 'work.exe'
    (tmp_path / 'work.cc').write_text(source)
    if Path(cc).stem.lower() == 'cl':
        flags = ['/nologo', '/EHsc', '/std:c++17', 'work.cc', f'/Fe:{binary}']
    else:
        flags = ['-std=c++17', 'work.cc', '-o', str(binary)]
    subprocess.run([cc, *flags], cwd=tmp_path, check=True)
    subprocess.run([binary], cwd=tmp_path, check=True)


def test_override_work_requires_a_candidate(tmp_path):
    path = B / 'blenkernel/intern/blendfile.cc'
    source = function(path, 'static bool mixar_needs_override_resync(')
    setup = function(path, 'static void setup_app_data(')
    branch = setup.split('if (mixar_needs_override_resync(bmain)) {')[1].split('phase.finish();')[0]
    slow, fast = branch.split('else {')
    assert 'BKE_lib_override_library_main_resync(' in slow
    assert 'BKE_lib_override_library_main_hierarchy_root_ensure(' in slow
    assert 'BKE_main_ensure_invariants' in fast and 'BKE_main_collection_sync_remap' in fast
    assert 'BKE_lib_override_library_main_operations_create' in fast
    execute(tmp_path, r"""
#include <cassert>
#include <cstring>
#include <vector>
struct ID {
  const char *name = "OBpart";
  bool linked=false, override_library=false, embedded=false, newid=false;
  int tag=0;
};
struct Main {
  struct { bool present = false; bool is_empty() {return !present;} } libraries;
  std::vector<ID> ids;
};
#define FOREACH_MAIN_ID_BEGIN(main, id) for (auto &elem : main->ids) { id = &elem;
#define FOREACH_MAIN_ID_END }
#define ID_IS_LINKED(id) id->linked
#define ID_IS_OVERRIDE_LIBRARY(id) id->embedded
#define ID_TAG_MISSING 1
#define GS(name) (name[0])
#define ID_GR 'G'
#define STREQ(a,b) (strcmp(a,b)==0)
""" + source + r"""
int main() {
  Main m;
  m.ids.resize(30000);
  auto needs = [&] {return mixar_needs_override_resync(&m);};
  assert(!needs());
  m.libraries.present=true;
  assert(needs());
  m.libraries.present=false;
  auto &last=m.ids.back();
  for (auto f : {&ID::linked,&ID::override_library,&ID::embedded,&ID::newid}) {
    last.*f=true;
    assert(needs());
    last.*f=false;
  }
  last.tag=1;
  assert(needs());
  last.tag=0;
  last.name="GROVERRIDE_RESYNC_LEFTOVERS";
  assert(needs());
}
""")


def test_outliner_counted_passes(tmp_path):
    folder = Path('editors/space_outliner')
    ol = B / folder
    pinned = Path(os.environ.get('MIXAR_UPSTREAM_DIR', ROOT / 'upstream')) / 'source/blender' / folder
    if not (pinned / 'outliner_query.cc').exists():
        pytest.skip('requires upstream Outliner')
    functions = [
        function(ol / 'outliner_draw_buttons.inc', 'static void outliner_draw_mode_column('),
        function(ol / 'outliner_draw.cc', 'static void outliner_tree_dimensions_impl('),
        function(pinned / 'outliner_query.cc', 'bool outliner_has_element_warnings('),
        function(ol / 'outliner_sync_from_scene.inc', 'static void outliner_select_sync_from_object('),
        function(pinned / 'outliner_sync.cc', 'static void outliner_select_sync_from_object(')
        .replace('outliner_select_sync_from_object', 'original'),
    ]
    execute(tmp_path, r"""
#include <algorithm>
#include <cassert>
#include <functional>
#include <vector>
int visits=0, buttons=0, dimensions=0, warnings=0, ensures=0;
struct Object {int mode=0;};
struct Main {}; struct Scene {struct Tools {int object_flag=0;} *toolsettings;};
struct TreeViewContext {Object *obact; Scene *scene;};
struct ViewLayer {};
struct Base { int flag=0; };
Base *BKE_view_layer_base_find(ViewLayer *, Object *) {return nullptr;}
void BKE_view_layer_synced_ensure(const Main &,const Scene *,ViewLayer *) {++ensures;}
template<typename T> T id_cast(void *p) {return static_cast<T>(p);}
struct TreeStoreElem {void *id; int flag=0;};
struct Warning {
  bool is_empty() const {return true;}
  Warning get_warning() {++warnings; return {};}
} warning;
template<typename T> using ListBaseT=std::vector<T>;
struct TreeElement {
  int xend=1; void *directdata=nullptr;
  Warning *abstract_element=&warning;
  ListBaseT<TreeElement> subtree;
};
struct Runtime {ListBaseT<TreeElement> tree;};
struct SpaceOutliner { Runtime *runtime; };
struct ARegion { int v2d; };
namespace ui {struct Block {};}
namespace tree_iterator {
  template<typename Fn> void all_open(SpaceOutliner &ol, Fn fn) {
    for (TreeElement &row:ol.runtime->tree) {++visits;fn(&row);}
  }
}
bool outliner_is_element_in_view(TreeElement *,const int *) {return visits<=20;}
void outliner_draw_mode_column_toggle(ui::Block *,TreeViewContext &,TreeElement *,bool) {++buttons;}
enum {OB_MODE_OBJECT=0,SCE_OBJECT_MODE_LOCK=1,BASE_SELECTED=1,TSE_ACTIVE=1,TSE_SELECTED=2};
#define TREESTORE(te) nullptr
#define TSELEM_OPEN(a,b) (++dimensions,true)
#define UI_UNIT_Y 20
""" + '\n'.join(functions) + r"""
int main() {
  Runtime r;
  r.tree.resize(30000);
  SpaceOutliner ol{&r};
  Object ob;
  Scene::Tools tools;
  Scene scene{&tools};
  TreeViewContext tvc{&ob,&scene};
  ARegion region{};
  outliner_draw_mode_column(nullptr,&region,tvc,&ol);
  assert(visits==0 && buttons==0);
  ob.mode=1;
  outliner_draw_mode_column(nullptr,&region,tvc,&ol);
  assert(visits==30000 && buttons==20);
  int w=0,h=0;
  outliner_tree_dimensions_impl(&ol,&r.tree,&w,&h);
  assert(dimensions==30000 && h==600000);
  assert(!outliner_has_element_warnings(ol) && warnings==30000);
  Main main;
  ViewLayer layer;
  Base base;
  TreeStoreElem old{&ob}, current{&ob};
  for (auto &row:r.tree) {
    row.directdata=&base;
    base.flag ^= BASE_SELECTED;
    original(main,&scene,&layer,&ob,&row,&old);
    outliner_select_sync_from_object(&layer,&ob,&row,&current);
    assert(old.flag==current.flag);
  }
  assert(ensures==30000);
}
""")


def test_no_idle_graph_or_status_lookup():
    wm = B / 'windowmanager/intern'
    render = function(wm / 'wm_draw.cc', 'static void wm_region_test_render_do_draw(')
    assert render.index('RE_ENGINE_DO_DRAW') < render.index('BKE_scene_ensure_depsgraph')
    assert 'BKE_scene_ensure_depsgraph' not in function(wm / 'wm_draw.cc', 'static bool wm_draw_update_test_window(')
    status = function(wm / 'wm_event_system.cc', 'void WM_window_cursor_keymap_status_refresh(')
    assert status.index('memcmp(') < status.index('CTX_data_main(C)')
    ev = function(wm / 'wm_event_system.cc', 'void wm_event_do_notifiers(')
    assert ev.index('messages_tag_count') < ev.index('WM_msgbus_handle(')


def test_library_tab_arms_and_stops(monkeypatch):
    from mixar.modules.agent_bubble.ui.operators import generations_pump as pump
    registered = []
    wm = SimpleNamespace(mixar_bubble_tab='AGENT', windows=[])
    timers = SimpleNamespace(is_registered=registered.__contains__,
                             register=lambda fn, **kw: registered.append(fn))
    monkeypatch.setattr(pump, 'bpy', SimpleNamespace(context=SimpleNamespace(window_manager=wm),
                                                    app=SimpleNamespace(timers=timers)))
    pump.register()
    assert not registered
    wm.mixar_bubble_tab = 'GENERATIONS'
    pump.arm_if_active(wm)
    pump.arm_if_active(wm)
    assert registered == [pump._tick] and pump._tick() == .25
    wm.mixar_bubble_tab = 'AGENT'
    assert pump._tick() is None


def test_origins_use_layer_state_once(tmp_path):
    folder = Path('draw/engines/overlay')
    upstream = Path(os.environ.get('MIXAR_UPSTREAM_DIR', ROOT / 'upstream')) / 'source/blender' / folder
    if not (upstream / 'overlay_origin.hh').exists():
        pytest.skip('requires upstream Origins')
    assert 'state.object_active = BKE_view_layer_active_object_get(ctx->view_layer)' in (
        upstream / 'overlay_instance.cc').read_text()

    def active_test(path):
        source = (path / 'overlay_origin.hh').read_text().split('void object_sync(')[1]
        start = source.index('\n', source.index('const bool is_library ='))
        end = source.index('select_buf_.select_append')
        return source[start:end] + 'return true; } return false;'

    execute(tmp_path, r"""
#include <cassert>
struct Matrix {int location() const {return 1;}};
struct Object {Matrix object_to_world() const {return {};}};
struct ViewLayer {Object *active;};
struct State {int depsgraph, scene; const ViewLayer *view_layer; Object *object_active;};
struct float4 {float4(int,float) {}};
int ensures=0, lookups=0;
int *DEG_get_bmain(int) {static int main;return &main;}
void BKE_view_layer_synced_ensure(int,int,ViewLayer *) {++ensures;}
Object *BKE_view_layer_active_object_get(const ViewLayer *layer) {++lookups;return layer->active;}
bool original(const State &state,const Object *ob) {
""" + active_test(upstream) + """
}
bool current(const State &state,const Object *ob) {
""" + active_test(B / folder) + """
}
int main() {
  Object active, other;
  ViewLayer layer{&active};
  State state{0,0,&layer,&active};
  for(int i=0;i<30000;i++) {
    auto ob=i==0?&active:&other;
    assert(original(state,ob)==current(state,ob));
  }
  assert(ensures==30000 && lookups==30000);
}
""")
