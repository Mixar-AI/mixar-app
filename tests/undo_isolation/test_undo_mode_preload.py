# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise native branch selection, reference re-resolution and window fixup."""

from pathlib import Path
import runpy
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[2]
KERNEL = ROOT / "src/source/blender/blenkernel/intern"
SYSTEM = (KERNEL / "undo_system.cc").read_text()
EDITOR = (KERNEL / "../../editors/undo/memfile_undo.cc").read_text()


def native(tmp_path, source):
    compiler = shutil.which("c++") or shutil.which("clang++") or shutil.which("g++")
    if not compiler:
        pytest.skip("needs C++20")
    binary = tmp_path / "probe"
    subprocess.run([compiler, "-std=c++20", "-Wall", "-Werror", "-x", "c++", "-",
                    "-I", str(KERNEL), "-I", str(Path(__file__).parent),
                    "-o", str(binary)], input=source, text=True, check=True)
    subprocess.run([str(binary)], check=True)


def test_abandoned_branch_and_disappearing_object(tmp_path):
    start = SYSTEM.index("static bool undosys_tab_step_is_global(")
    end = SYSTEM.index("/**\n * Would #undosys_tab_step_decode", start)
    retire = (KERNEL / "undo_tabs_discard.hh").read_text()
    retire = retire[retire.index("static void undosys_tab_discard_redo"):retire.index("/* BM_log_entry_drop")]
    native(tmp_path, r"""
#include <cassert>
#include <cstdint>
#include <cstring>
#include <set>
#include <string>
#include <vector>
#define STREQ(a,b) (!strcmp(a,b))
#define CLOG_DEBUG(...) ((void)0)
#define RPT_(x) x
#define UNDO_NESTED_CHECK_BEGIN ((void)0)
#define UNDO_NESTED_CHECK_END ((void)0)
constexpr int UNDOTYPE_FLAG_DECODE_ACTIVE_STEP = 1;
enum eUndoStepDir {STEP_UNDO, STEP_REDO};
template<class T> struct Set : std::set<T> {void add(T v) {this->insert(v);}};
template<class T> struct Vector : std::vector<T> {void append(T v) {this->push_back(v);}};
struct bContext {};
struct ID {};
struct UndoRefID {ID *ptr; const char *name;};
struct UndoStep;
struct Type {
  const char *identifier;
  void (*step_foreach_ID_ref)(UndoStep *, void (*)(void *, UndoRefID *), void *);
  int flags = 0;
  void (*step_decode)(bContext *, void *, UndoStep *, eUndoStepDir, bool) = nullptr;
};
struct UndoStep {
  Type *type;
  UndoStep *prev = nullptr;
  unsigned mixar_tab_uid = 1;
  bool skip = false, mixar_abandoned = false, mixar_last_translation = false, mixar_live_batch = false;
  UndoStep *next = nullptr;
  void *mixar_cursors = nullptr;
  bool mixar_break_before = false, use_old_bmain_data = true, mixar_mode_barrier = false;
};
struct UndoStack {
  UndoStep *step_active = nullptr;
  struct {UndoStep *tail; UndoStep *last() {return tail;}} steps;
  UndoStep *mixar_reuse_source = nullptr;
  unsigned mixar_reuse_tab = 0;
};
void *G_MAIN = nullptr;
ID object;
UndoRefID ref{&object, "OBCube"};
UndoStep *cursor = nullptr;
template<class T> T *MEM_new(const char *) {return new T;}
struct TabCursors {
  UndoStep **lookup_ptr(unsigned){return nullptr;}
  void add_overwrite(unsigned, UndoStep *value) {cursor = value;}
  void remove(unsigned) {cursor = nullptr;}
} cursors;
TabCursors *tab_cursors_get(UndoStack *, bool) {return &cursors;}
UndoStep *undosys_tab_newest_step(UndoStack *stack, unsigned) {return stack->steps.tail;}
bool walked = false;
void BKE_undo_tabs_note_tab_walk() {walked = true;}
void BKE_undo_tabs_live_owners_note(void *) {}
struct UndoProfile {void mark(const char *) {}};
int mode = 0, reads = 0, active = 0;
bool disappear = false, present = true;
void undosys_id_ref_resolve(void *, UndoRefID *id) {
  id->ptr = disappear && reads ? nullptr : &object;
}
bool BKE_undo_tabs_ids_owned(void *, unsigned, const Vector<ID *> &ids, std::string *,
                             UndoStack *, UndoStep *) {return ids.size() == 1 && ids[0];}
bool BKE_undo_tabs_partial_begin(void *, UndoStack *, unsigned, UndoStep *, std::string *,
                                 bool = false) {++active; return true;}
bool BKE_undo_tabs_preload_has_refs(UndoStep *, const Vector<ID *> &, std::string *) {
  return present;
}
bool undosys_step_decode(bContext *, void *, UndoStack *, UndoStep *, eUndoStepDir, bool) {
  ++reads; return true;
}
void BKE_undo_tabs_partial_end() {--active;}
void BKE_undo_tabs_walk_restored_note(UndoStep *) {}
bool BKE_undo_tabs_partial_source_valid() {return true;}
Type *BKE_UNDOSYS_TYPE_MEMFILE;
std::vector<UndoStep *> removed;
void undosys_step_free_and_unlink(UndoStack *stack, UndoStep *s) {
  assert(s != stack->step_active && s->next && !s->next->mixar_abandoned);
  removed.push_back(s);
  s->prev->next = s->next;
  s->next->prev = s->prev;
}
""" + SYSTEM[start:end] + retire + r"""
int main() {
  Type file{"GLOBAL_UNDO", nullptr};
  BKE_UNDOSYS_TYPE_MEMFILE = &file;
  Type mesh{"EDIT_MESH", [](UndoStep *, auto cb, void *p){cb(p,&ref);}, 0,
            [](bContext *, void *, UndoStep *, eUndoStepDir, bool){++mode;}};
  UndoStep base{&file}, old_pre{&file,&base,1,true}, dead{&file,&old_pre}, foreign{&file,&dead,2};
  UndoStep internal{&file,&foreign,1,true}, edit{&mesh,&internal}, later{&file,&edit};
  UndoStack stack{&edit, {&edit}};
  for (auto *s = &edit; s->prev; s = s->prev) s->prev->next = s;
  dead.use_old_bmain_data = false;
  undosys_tab_discard_redo(&stack, edit.prev, &base, 1);
  assert((removed == std::vector<UndoStep *>{&dead,&old_pre}));
  assert(foreign.prev == &base && !foreign.use_old_bmain_data && foreign.mixar_break_before);
  assert(internal.prev == &foreign && edit.prev == &internal);
  assert(!internal.mixar_abandoned && !foreign.mixar_abandoned);
  assert(undosys_tab_preload_step(&later, &edit, STEP_UNDO) == &internal);
  edit.prev = &base;
  assert(undosys_tab_preload_step(&later, &edit, STEP_UNDO) == &base);
  assert(undosys_tab_preload_step(&base, &edit, STEP_REDO) == &base);
  auto apply = [&]{return undosys_tab_step_decode(&stack,nullptr,1,&edit,STEP_UNDO,true,
                                                  nullptr,&internal);};
  present = false;
  assert(!apply() && !reads && !mode && !active);
  stack.steps.tail = &later;
  cursor = &later;
  present = true; disappear = true;
  assert(!apply() && reads == 1 && !mode && !active);
  assert(cursor == &internal && walked);
  disappear = false;
  assert(apply() && reads == 2 && mode == 1 && !active);
}
""")


def test_live_restore_window_consistency(tmp_path):
    code = (KERNEL / "blendfile.cc").read_text()
    start = code.index("static void view3d_data_consistency_ensure(")
    end = code.index("/* Even an empty override resync", start)
    native(tmp_path, r"""
#include <cassert>
#define STRNCPY(a,b) a=b
#define STRNCPY_UTF8(a,b) a=b
#define MEM_delete(x) delete x
#define MEM_SAFE_DELETE(x) delete x; x=nullptr
constexpr int RGN_TYPE_WINDOW = 1, SPACE_VIEW3D = 2, G_FILE_RECOVER_READ = 4;
template<class T> struct ListBaseT {
  T *p = nullptr;
  T *first() {return p;}
  T *begin() {return p;}
  T *end() {return p ? p+1 : nullptr;}
};
struct Base {int local_view_bits = 0; Base *next = nullptr;};
struct ViewLayer {ListBaseT<Base> object_bases; const char *name = "Layer";};
struct Scene {ListBaseT<ViewLayer> view_layers; int *camera = nullptr;};
struct RegionView3D {int *localvd = new int;};
struct ARegion {void *regiondata; int regiontype = RGN_TYPE_WINDOW;};
struct SpaceLink {int spacetype = SPACE_VIEW3D; ListBaseT<ARegion> regionbase;};
struct View3D : SpaceLink {
  int *camera = nullptr;
  View3D *localvd = nullptr;
  int local_view_uid = 1;
  bool scenelock = true;
};
struct ScrArea {ListBaseT<SpaceLink> spacedata; ListBaseT<ARegion> regionbase;};
struct bScreen {ListBaseT<ScrArea> areabase;};
struct wmWindow {bScreen *workspace_hook; Scene *scene; const char *view_layer_name = "";};
struct wmWindowManager {ListBaseT<wmWindow> windows;};
struct bContext {wmWindowManager *wm;};
struct Main {ListBaseT<Scene> scenes; bool is_memfile_undo_written = true;
  bool recovered = false; int filepath = 0;};
struct {int fileflags, filepath_last_blend;} G;
auto BKE_workspace_active_screen_get(bScreen *s) {return s;}
auto BKE_view_layer_find(Scene *s, const char *) {return s->view_layers.first();}
auto CTX_wm_manager(bContext *c) {return c->wm;}
Scene *CTX_data_scene(bContext *c) {return c->wm->windows.first()->scene;}
ViewLayer *BKE_undo_tabs_batch_layer() {return nullptr;}
auto CTX_wm_screen(bContext *c) {return c->wm->windows.first()->workspace_hook;}
int refresh = 0;
void BKE_screen_gizmo_tag_refresh(bScreen *) {++refresh;}
void IMB_colormanagement_check_file_config(Main *) {}
""" + code[start:end] + r"""
int main() {
  Base base{1};
  ViewLayer layer{{&base}};
  int cam1, cam2;
  Scene scene{{&layer}, &cam1};
  View3D v;
  v.camera = &cam2;
  v.localvd = new View3D;
  RegionView3D rv;
  ARegion region{&rv};
  ScrArea area{{&v},{&region}};
  bScreen screen{{&area}};
  wmWindow window{&screen,&scene};
  wmWindowManager wm{{&window}};
  bContext c{&wm};
  Main main{{&scene}};
  BKE_undo_tabs_finish_live_restore(&c,&main,false);
  assert(!main.is_memfile_undo_written && refresh == 1);
  main.is_memfile_undo_written = true;
  BKE_undo_tabs_finish_live_restore(&c,&main,true);
  assert(!main.is_memfile_undo_written && refresh == 2);
  assert(v.camera == &cam1 && v.localvd->camera == &cam1);
  v.scenelock = false; v.camera = &cam2; base.local_view_bits = 0;
  BKE_undo_tabs_finish_live_restore(&c,&main,true);
  assert(v.camera == &cam2 && !v.localvd && !v.local_view_uid && !rv.localvd);
}
""")


def test_restore_callers_and_branch_replay():
    assert "BKE_undo_tabs_finish_live_restore(C, bmain, false)" in EDITOR
    assert "BKE_undo_tabs_finish_live_restore(C, bmain, true)" in EDITOR
    assert "replaced ? BKE_undo_tabs_restore_flags(*id)" in EDITOR
    assert "flags |= BKE_undo_tabs_restore_flags(id)" in (KERNEL / "undo_tabs_transform.hh").read_text()
    assert "!us_iter->mixar_abandoned" in SYSTEM
    assert "!next->mixar_abandoned" in SYSTEM
    assert "BKE_undo_tabs_preload_has_refs(preload, refs, r_reason)" in SYSTEM
    qa = ROOT / "tests/qa"
    assert "undo_branch_sequences.py" in (qa / "undo_walk_sequences.py").read_text()
    schedule = runpy.run_path(str(qa / "undo_branch_sequences.py"))["schedule"]
    assert list(schedule(100)) != list(schedule(101))
    for seed in range(10):
        kinds = set(schedule(seed))
        for name in ("text", "image", "edit", "local", "camera"):
            assert (False, name) in kinds and (True, name) in kinds
        assert (True, "bevel") in kinds


def test_mode_preflight_reads_only_identity_headers(tmp_path):
    code = (KERNEL / "undo_tabs_changes.hh").read_text()
    chunks = (KERNEL / "undo_tabs_chunks.hh").read_text()
    header = chunks[chunks.index("static int64_t chunk_id_offset"):chunks.index("/** ID struct addresses")]
    start = code.index("bool BKE_undo_tabs_preload_has_refs(")
    end = code.index("static bool step_is_memfile", start)
    native(tmp_path, r"""
#include "undo_work_stubs.hh"
#include <span>
using namespace blender;
#define STREQLEN(x,y,n) (!strncmp(x,y,n))
#define RPT_(x) x
constexpr uint32_t UNDO_TAB_DOCUMENT = 0;
template<class T> using Span = std::span<T>;
UndoTabsMemfileGetFn g_memfile_get = [](const UndoStep *s) { return s->file; };
enum class UndoPartialDecision {Keep, Restore};
bool armed = false;
bool BKE_undo_tabs_partial_active() {return armed;}
UndoPartialDecision BKE_undo_tabs_partial_decide(uint32_t uid, bool) {
  return uid == 9 ? UndoPartialDecision::Keep : UndoPartialDecision::Restore;
}
""" + header + code[start:end] + r"""
int main() {
  ID cube(7), global(9);
  strcpy(cube.name, "OBCube");
  UndoOwnerMap map;
  Chunk first{nullptr,7,nullptr,0};
  MemFile file{{&first}};
  UndoStep step{&file,&map};
  ID *refs[]{&cube,&cube,nullptr};
  std::string why;
  auto check = [&] {return BKE_undo_tabs_preload_has_refs(&step,refs,&why);};
  assert(!check() && !why.empty());
  refs[2] = &global;
  armed = true;
  assert(!check());
  for (int size : {24,32}) {
    std::vector<char> bytes(size + sizeof(ID));
    memcpy(bytes.data()+size, &cube, sizeof(ID));
    first.buf = bytes.data();
    first.size = bytes.size();
    assert(check());
    first.id_session_uid++;
    assert(!check()); // Same name, different allocation.
    first.id_session_uid--;
    bytes[size+offsetof(ID,name)+2] = 'X';
    assert(!check()); // Same UID, another name.
  }
}
""")


def test_document_snapshot_of_discarded_cursor(tmp_path):
    """Restore the foreign snapshot, then use the real tab undo target selection."""
    function = runpy.run_path(str(ROOT / "tests/test_outliner_delta.py"))["function"]
    discard = (KERNEL / "undo_tabs_discard.hh").read_text().split("/* BM_log_entry_drop")[0]
    discard = discard[discard.index("static void"):]
    native(tmp_path, r"""
#include <cassert>
#include <cstdint>
#include <map>
#include <set>
#include <string>
#include <vector>
#define RPT_(s) s
constexpr int UNDO_TAB_DOCUMENT = 0, UNDOTYPE_FLAG_DECODE_ACTIVE_STEP = 1, STEP_UNDO = -1;
struct Type {int flags=0;} file;
Type *BKE_UNDOSYS_TYPE_MEMFILE=&file;
struct bContext {};
template<typename T> T *MEM_new(const char *) {return new T;}
template<typename T> struct Set : std::set<T> {
  void add(T x){this->insert(x);}
  bool is_empty(){return this->empty();}
};
template<typename T> struct Vector : std::vector<T> {using std::vector<T>::vector; void append(T x){this->push_back(x);}};
struct UndoStep {
  unsigned mixar_tab_uid;
  int x;
  UndoStep *prev=nullptr, *next=nullptr;
  Type *type=&file;
  bool skip=false, mixar_abandoned=false, mixar_break_before=false;
  bool mixar_mode_barrier=false, use_old_bmain_data=true;
  void *mixar_cursors=nullptr;
};
struct TabCursors : std::map<unsigned,UndoStep *> {
  struct Item {unsigned key; UndoStep *value;};
  Vector<Item> items(){
    Vector<Item> v;
    for(auto [k,p]:*this)v.append({k,p});
    return v;
  }
  Vector<Item> items() const {return const_cast<TabCursors *>(this)->items();}
  void add_overwrite(unsigned k,UndoStep *p){(*this)[k]=p;}
  void add(unsigned k,UndoStep *p){assert(emplace(k,p).second);}
  UndoStep **lookup_ptr(unsigned k){return contains(k)?&at(k):nullptr;}
  bool is_empty()const{return empty();}
  void remove(unsigned k){erase(k);}
};
struct UndoStack {Vector<UndoStep> steps; UndoStep *step_active; TabCursors cursors;};
TabCursors *tab_cursors_get(UndoStack *s,bool){return &s->cursors;}
int BLI_findindex(Vector<UndoStep> *, UndoStep *p){return p->mixar_abandoned?-1:0;}
""" + function(SYSTEM, "static void tab_cursors_drop_step(") +
        function(SYSTEM, "static void tab_cursors_forget_step(") + r"""
void undosys_step_free_and_unlink(UndoStack *s,UndoStep *p){
  tab_cursors_forget_step(s,p);
  p->prev->next=p->next;
  p->next->prev=p->prev;
}
int x;
bool BKE_undo_tabs_can_open(...){return true;}
UndoStep *undosys_tab_preload_step(...){return nullptr;}
bool undosys_tab_step_check(...){return true;}
bool undosys_tab_step_decode(...){assert(false);return false;}
bool undosys_tab_step_apply(UndoStack *,bContext *,unsigned,UndoStep *p,int,std::string *,UndoStep *){
  x=p->x; return true;
}
""" + discard + "\n".join(function(SYSTEM, signature) for signature in [
        "static UndoStep *undosys_tab_newest_step(", "UndoStep *BKE_undosys_tab_cursor(",
        "void BKE_undosys_tab_cursors_clear(", "void BKE_undosys_tab_cursors_restore(",
        "static void undosys_tab_cursors_pin_after_document_walk(UndoStack *ustack)\n{",
        "bool BKE_undosys_tab_step_undo("]) + r"""
int main(){
  for(int at : {2,1,3}){
    UndoStack stack{{{1,0},{1,1},{1,2},{1,3},{2,at},{1,4}}};
    auto *s=stack.steps.data();
    for(int i=1;i<=5;i++){s[i].prev=s+i-1; s[i-1].next=s+i;}
    TabCursors snapshot;
    if(at!=3) snapshot.add(1,s+at);
    s[4].mixar_cursors=&snapshot;
    stack.step_active=s+5;
    stack.cursors.add(1,s+1);
    undosys_tab_discard_redo(&stack,s+4,s+1,1);
    assert(s[1].next==s+4 && s[4].prev==s+1);
    stack.step_active=s+4;
    x=s[4].x;
    BKE_undosys_tab_cursors_restore(&stack,s+4);
    undosys_tab_cursors_pin_after_document_walk(&stack);
    assert(BKE_undosys_tab_step_undo(&stack,nullptr,1,nullptr));
    assert(x==(at==1?0:1));
  }
}
""")


def test_cache_eviction_keeps_the_surviving_reader(tmp_path):
    function = runpy.run_path(str(ROOT / "tests/test_outliner_delta.py"))["function"]
    partial = (KERNEL / "undo_tabs_partial.cc").read_text()
    native(tmp_path, r"""
#include <cassert>
#include <vector>
struct UndoStep {unsigned mixar_serial;};
struct {int drops = 0; void reset() {++drops;}} shared_history;
namespace undo_tabs {struct Bindings {unsigned serial, keys;} bindings;}
struct Entry {struct Key {const UndoStep *a, *b;} key;};
struct Cache : std::vector<Entry> {
  bool is_empty() const {return empty();}
  void remove_if(auto pred) {std::erase_if(*this, pred);}
  bool released = false;
  void clear() {assert(empty()); released = true;}
} g_eq_cache;
""" + function((KERNEL / "undo_tabs_changes.hh").read_text(), "static void forget_comparisons(")
           + function(partial, "void BKE_undo_tabs_step_caches_forget(") + r"""
int main() {
  UndoStep p{1}, d1{2}, d2{3}, f{4};
  undo_tabs::bindings = {p.mixar_serial, 99};
  for (auto pair : {Entry{{&d1,&p}}, Entry{{&p,&d1}}, Entry{{&p,&f}}, Entry{{&d2,&f}}}) {
    g_eq_cache.push_back(pair);
  }
  BKE_undo_tabs_step_caches_forget(&d2);
  BKE_undo_tabs_step_caches_forget(&d1);
  assert(shared_history.drops == 2);
  assert(g_eq_cache.size()==1 && g_eq_cache[0].key.a==&p && g_eq_cache[0].key.b==&f);
  assert(undo_tabs::bindings.serial==1 && undo_tabs::bindings.keys==99);
  BKE_undo_tabs_step_caches_forget(&p);
  assert(g_eq_cache.released && g_eq_cache.empty() && !undo_tabs::bindings.serial && !undo_tabs::bindings.keys);
}
""")


def test_own_memfile_between_two_mode_steps(tmp_path):
    """Separate in Edit Mode: the hidden memfile between two edit steps is loaded."""
    start = SYSTEM.index("static bool undosys_tab_step_is_global(")
    end = SYSTEM.index("/* Resolve afresh after a preload.", start)
    native(tmp_path, r"""
#include <cassert>
#include <cstring>
#include <set>
#include <string>
#define STREQ(a,b) (!strcmp(a,b))
constexpr int UNDOTYPE_FLAG_DECODE_ACTIVE_STEP = 1;
enum eUndoStepDir {STEP_UNDO, STEP_REDO};
template<class T> struct Set : std::set<T> {void add(T v) {this->insert(v);}};
struct UndoRefID {const char *name;};
struct UndoStep;
struct Type {
  const char *identifier;
  void (*step_foreach_ID_ref)(UndoStep *, void (*)(void *, UndoRefID *), void *);
  int flags = 0;
};
struct UndoStep {
  Type *type;
  unsigned mixar_tab_uid = 1;
  bool skip = false, mixar_abandoned = false;
  UndoStep *prev = nullptr, *next = nullptr;
};
UndoRefID ref{"OBCube"};
""" + SYSTEM[start:end] + r"""
int main() {
  auto names = [](UndoStep *, auto cb, void *p) {cb(p, &ref);};
  Type file{"GLOBAL_UNDO", nullptr}, mesh{"EDIT_MESH", names};
  Type paint{"IMAGE", names, UNDOTYPE_FLAG_DECODE_ACTIVE_STEP}, sculpt{"SCULPT", nullptr};
  UndoStep base{&file}, other{&file, 2}, select{&mesh}, foreign{&file, 2};
  UndoStep pre{&file, 1, true}, separate{&mesh}, move{&mesh};
  UndoStep *order[] = {&base, &other, &select, &foreign, &pre, &separate, &move};
  for (int i = 1; i < 7; i++) {
    order[i]->prev = order[i - 1];
    order[i - 1]->next = order[i];
  }
  auto undo = [&] {return undosys_tab_preload_step(&separate, &select, STEP_UNDO);};
  auto redo = [&] {return undosys_tab_preload_step(&select, &separate, STEP_REDO);};
  /* Undo loads the state below the earlier step, redo the hidden memfile with
   * the new object. A step with no memfile behind it loads nothing. */
  assert(undo() == &other && redo() == &pre);
  assert(!undosys_tab_preload_step(&move, &separate, STEP_UNDO));
  assert(!undosys_tab_preload_step(&separate, &move, STEP_REDO));
  /* Another tab's memfile between them, or a retired one, is not this tab's state. */
  pre.mixar_tab_uid = 2;
  assert(!undo() && !redo());
  pre.mixar_tab_uid = 1;
  pre.mixar_abandoned = true;
  assert(!undo() && !redo());
  pre.mixar_abandoned = false;
  /* Steps the walk does not join are not "between". */
  assert(!undosys_tab_preload_step(&separate, &select, STEP_REDO));
  /* Delta and reference-free steps keep their earlier rules: no redo onto a
   * delta step, no walk leaving one, no step that names no datablocks. */
  separate.type = &paint;
  assert(!redo() && !undo());
  separate.type = &mesh;
  select.type = &sculpt;
  assert(!undo());
}
""")
