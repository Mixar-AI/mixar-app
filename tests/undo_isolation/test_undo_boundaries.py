# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise production document walks, editor handlers and memfile failure boundaries."""
from pathlib import Path
import runpy

import pytest

ROOT = Path(__file__).resolve().parents[2]
native = runpy.run_path(str(ROOT / "tests/test_outliner_delta.py"))["run_cpp"]
B = ROOT / "src/source/blender"
SYSTEM = (B / "blenkernel/intern/undo_system.cc").read_text()
MEM = (B / "editors/undo/memfile_undo.cc").read_text()
ED = (B / "editors/undo/ed_undo.cc").read_text()


def function(text, sig):
    start = text.index(sig)
    return text[start:text.index("\n}", start)+2] + "\n"


def test_absent_arrays_and_invalid_storage(tmp_path):
    writer = (B / "blenloader/intern/writefile.cc").read_text()
    code = writer[writer.index("static size_t checked_array_size"):writer.index("/* Only the typed numeric")]
    code += function(writer, "void BlendWriter::write_double_array(")
    pointer = writer.split("void BlendWriter::write_pointer_array", 1)[1].split("  if (this->wd->ww", 1)[0]
    native(tmp_path, r"""
#include <algorithm>
#include <cassert>
#include <cstdint>
using std::size_t;
struct WriteData {struct {bool critical_error=false;} validation_data;};
void write_numeric_array(WriteData *, size_t bytes, const void *) {assert(!bytes);}
struct BlendWriter {
 WriteData *wd;
 void write_raw(size_t n,const void *) {assert(!n);}
 void write_char_array(int64_t,const char *);
 void write_double_array(int64_t,const double *);
 void write_pointer_array(int64_t,const void *);
};
""" + code + "void BlendWriter::write_pointer_array" + pointer + r"""
 assert(false);
}
int main() {
 WriteData wd;
 BlendWriter w{&wd};
 w.write_char_array(-1,nullptr);
 w.write_double_array(-1,nullptr);
 w.write_pointer_array(-1,nullptr);
 assert(!wd.validation_data.critical_error);
 w.write_pointer_array(3,nullptr);
 double d=0;
 w.write_double_array(-1,&d);
 assert(wd.validation_data.critical_error);
 wd.validation_data.critical_error=false;
 w.write_double_array(INT64_MAX,&d);
 assert(wd.validation_data.critical_error);
}
""")


def test_encode_report_once(tmp_path):
    native(tmp_path, r"""
#include <cassert>
struct bContext {};
struct Main {bool is_memfile_undo_flush_needed=false, is_memfile_undo_written=true,
                  use_memfile_full_barrier=false;};
struct UndoStep {int data_size; bool use_old_bmain_data; void *mixar_owners;};
bool fail;
struct Data {struct {struct {bool is_empty(){return fail;}} chunks;} memfile;int undo_size;} data;
bool undo_forced_checkpoint=true;
struct UndoLinkCheck {explicit UndoLinkCheck(Main &){} static bool enabled(){return true;}};
constexpr int UNDO_TAB_DOCUMENT=0;
int BKE_undo_tabs_push_tab(bContext *) {return 1;}
void memfile_prepare_flush(Main &,bool forced,void *,int) {assert(forced);}
#define MEM_SAFE_DELETE(p) do { delete p; p=nullptr; } while (0)
template<class T> T *MEM_new(const char *, Main &m) { return new T(m); }
struct MemFileUndoStep {UndoStep step; Data *data; bool forced; UndoLinkCheck *links;};
struct UndoStack {void *mixar_reuse_source=&data;} stack;
struct Mixar_StallScope {Mixar_StallScope(const char *, const char *) {}};
enum {BKE_UNDOSYS_TYPE_MEMFILE, RPT_WARNING, RPT_ERROR};
UndoStack *ED_undo_stack_get(){return &stack;}
void ED_editors_flush_edits_ex(Main *,bool) {}
UndoStep *BKE_undosys_step_find_by_type(UndoStack *,int){return nullptr;}
Data *BKE_memfile_undo_encode(Main *,Data *){return &data;}
void BKE_memfile_undo_free(Data *){}
int reports;
int *CTX_wm_reports(bContext *C){assert(C);return &reports;}
void BKE_report(int *,int,const char *){++reports;}
""" + function(MEM, "static bool memfile_undosys_step_encode(") + r"""
int main(){
 Main main;
 bContext C;
 MemFileUndoStep us{};
 assert(memfile_undosys_step_encode(&C,&main,&us.step) && !reports);
 assert(us.step.data_size==data.undo_size && us.links);
 MEM_SAFE_DELETE(us.links);
 fail=true;
 assert(!memfile_undosys_step_encode(&C,&main,&us.step));
 assert(reports==1 && !us.data && !us.links && main.use_memfile_full_barrier);
 assert(!memfile_undosys_step_encode(nullptr,&main,&us.step) && reports==2);
}
""")


def test_recalc_by_restore_kind(tmp_path):
    block = MEM[MEM.index("      /* Foreign pushes"):].split("    FOREACH_MAIN_ID_END")[0]
    fixture = Path(__file__).with_name("undo_recalc_work.cc").read_text()
    native(tmp_path, fixture.replace("// TAG_RESTORED", block))


HEADER = (B / "blenkernel/BKE_undo_system.hh").read_text()
LOAD_DECL = HEADER[HEADER.index("bool BKE_undosys_step_load_data_ex("):].split(";", 1)[0] + ";"
WALK_TYPES = r"""
#include <cassert>
#include <vector>
#include <string>
#include <cstdint>
#include <cstring>
#define CLOG_DEBUG(...) ((void)0)
#define CLOG_INFO(...) ((void)0)
#define CLOG_ERROR(...) ((void)0)
#define CLOG_WARN(...) ((void)0)
#define BLI_assert assert
#define BLI_assert_msg(x,...) assert(x)
#define UNDO_NESTED_ASSERT(x)
#define ELEM(x,a,b) ((x)==(a) || (x)==(b))
#define STREQ(a,b) (!strcmp(a,b))
#define JOIN2(a,b) a##b
#define JOIN(a,b) JOIN2(a,b)
template<class T> struct Defer {T f; ~Defer(){f();}};
template<class T> Defer(T)->Defer<T>;
#define BLI_SCOPED_DEFER(...) Defer JOIN(d,__LINE__){__VA_ARGS__}
template<class T> struct Vector : std::vector<T> {void append(T t){this->push_back(t);}};
enum eUndoStepDir {STEP_UNDO=-1, STEP_INVALID=0, STEP_REDO=1};
enum {UNDOTYPE_FLAG_DECODE_ACTIVE_STEP=1, UNDO_TAB_DOCUMENT=0};
struct Type {int flags=0; void *step_foreach_ID_ref=nullptr;};
Type file, edit{0,&file}, sculpt{1}, paint{1,&file};
auto *BKE_UNDOSYS_TYPE_MEMFILE=&file;
struct UndoStep {
 Type *type;
 UndoStep *prev=nullptr,*next=nullptr;
 bool skip=false,mixar_abandoned=false,is_applied=true;
 const char *name="test";
 uint64_t mixar_serial=0;
};
struct UndoStack {UndoStep *step_active;int steps=0;};
struct bContext {};
int G_MAIN, position, dead, strokes, retired_files;
bool enabled, diverged, armed, fail, bad_open;
bool BKE_undo_tabs_enabled(){return enabled;}
"""
WALK_IMPL = r"""
bool BKE_undo_tabs_partial_active(){return armed;}
void BKE_undo_tabs_whole_document_begin(){armed=true;}
void BKE_undo_tabs_partial_end(){armed=false;}
void BKE_undo_tabs_walk_restored_note(UndoStep *){}
void BKE_undosys_tab_cursors_restore(UndoStack *,UndoStep *){}
void undosys_tab_cursors_pin_after_document_walk(UndoStack *){}
void BKE_undo_tabs_live_owners_note(int){}
void undosys_stack_validate(UndoStack *,bool){}
bool BKE_undo_tabs_can_open(UndoStep *){return !bad_open;}
bool undosys_step_decode(bContext *,int,UndoStack *,UndoStep *s,eUndoStepDir dir,bool final){
 if(fail) return false;
 if(s->mixar_abandoned && s->type!=&file){++dead;return false;}
 if(s->mixar_abandoned) ++retired_files;
 if(s->type->flags && !(dir==STEP_UNDO && final)){
   assert(s->is_applied==(dir==STEP_UNDO));
   s->is_applied=!s->is_applied;
   strokes+=int(dir);
 }
 if(s->type==&file) position=s->prev?1:0;
 return true;
}
void link(UndoStep &a,UndoStep &b){a.next=&b;b.prev=&a;}
""" + LOAD_DECL + SYSTEM[SYSTEM.index("eUndoStepDir BKE_undosys_step_calc_direction("):
             SYSTEM.index("bool BKE_undosys_step_load_data(")]


def test_document_walk_modes(tmp_path):
    native(tmp_path, WALK_TYPES + r"""
bool BKE_undo_tabs_live_diverged(){return diverged;}
void BKE_undo_tabs_note_document_walk(){}
void BKE_undo_tabs_note_push(){}
""" + WALK_IMPL + r"""
int main(){
 for(int i=0;i<3;++i){
  enabled=i==0; diverged=i==1;
  for(Type *type:{&edit,&sculpt,&paint}){
   UndoStep a{&file}, discarded{&file}, mode{type}, b{&file};
   link(a,discarded);link(discarded,mode);link(mode,b);
   discarded.skip=discarded.mixar_abandoned=mode.skip=mode.mixar_abandoned=true;
   retired_files=0;
   UndoStack stack{&b};
   auto walk=[&](UndoStep *s,bool skip=true){
     return BKE_undosys_step_load_data_ex(&stack,nullptr,s,nullptr,skip);
   };
   assert(walk(&mode) && stack.step_active==&a && !position && !dead && !armed);
   assert(walk(&discarded) && stack.step_active==&b && position && !dead && !armed);
   assert(retired_files == (enabled || diverged ? 0 : 2));
   assert(!walk(&mode,false) && stack.step_active==&b);
   if(type==&edit) continue;
   // Live deltas must still be consumed exactly once in each direction.
   link(a,mode);
   mode.skip=mode.mixar_abandoned=false;
   strokes=1;
   assert(walk(&a) && !strokes && !mode.is_applied);
   assert(walk(&b) && strokes==1 && mode.is_applied);
   stack.step_active=&mode;
   assert(walk(&a) && !strokes && !mode.is_applied);
   if(enabled || diverged) {
     stack.step_active=&mode;
     assert(walk(&a) && !strokes);
   }
  }
 }
}
""")


def test_restore_result_is_read_only_rna():
    rna = (B / "makesrna/intern/rna_wm_mixar_undo.cc").read_text()
    prop = rna.split('RNA_def_property(srna_wm, "mixar_last_undo_restored",', 1)[1]
    prop = prop.split("prop = RNA_def_property(", 1)[0]
    assert "PROP_BOOLEAN" in prop
    assert '"rna_WindowManager_mixar_last_undo_restored_get", nullptr' in prop
    assert "RNA_def_property_clear_flag(prop, PROP_EDITABLE)" in prop


def operator_probe():
    tabs = (B / "blenkernel/intern/undo_tabs.cc").read_text()
    # Run the actual walk bookkeeping and read it through the RNA getters during post.
    start = tabs.index("static bool g_live_diverged")
    state = tabs[start:tabs.index("bool BKE_undo_tabs_enabled(", start)]
    start = tabs.index("\n}", tabs.index("void BKE_undo_tabs_set_enabled(")) + 2
    state += tabs[start:tabs.index("bool BKE_undo_tabs_live_diverged(", start)]
    state += function(tabs, "bool BKE_undo_tabs_live_diverged(")
    rna = (B / "makesrna/intern/rna_wm_mixar_undo.cc").read_text()
    getter = "static bool rna_WindowManager_mixar_last_undo_restored_get("
    state += function(rna, "static bool rna_WindowManager_mixar_last_undo_document_get(")
    # An older binary treated every post as a restore.
    state += function(rna, getter) if getter in rna else getter + "PointerRNA *){return true;}"
    walk = WALK_TYPES + """
namespace blender {
struct PointerRNA {};
void undo_tabs_forget_reader_output(){}
""" + state + """
}
using namespace blender;
""" + WALK_IMPL
    start = ED.index("\n}", ED.index("static void ed_undo_step_post(")) + 2
    body = ED[start:ED.index("static bool ed_undo_grouped_check_by_name")]
    return walk + r"""
using wmOperatorStatus=int;
enum {OPERATOR_FINISHED, OPERATOR_CANCELLED};
enum eReportType {RPT_INFO,RPT_WARNING,RPT_DEBUG};
struct UndoProfile {void mark(const char *){}};
struct ReportList {};
struct Runtime {UndoStack *undo_stack;};
struct wmWindowManager {Runtime *runtime; int op_undo_depth=0;};
struct wmWindow {int scene;};
Runtime rt;
wmWindowManager manager{&rt};
wmWindow win;
int pre,post,warnings,tab;
UndoStep *indexed;
auto CTX_wm_manager(bContext *){return &manager;}
auto CTX_wm_window(bContext *){return &win;}
int ed_undo_window_tab(bContext *){return tab;}
bool BKE_undo_tab_scene_is_working(int){return false;}
void BKE_report(ReportList *,eReportType type,const char *){warnings+=type==RPT_WARNING;}
struct Main {void *lock;};
struct Scene {int id;};
struct {int debug;} G;
enum {G_DEBUG_IO=1,BKE_CB_EVT_UNDO_PRE,BKE_CB_EVT_REDO_PRE};
Main *CTX_data_main(bContext *){return nullptr;}
Scene *CTX_data_scene(bContext *){static Scene scene;return &scene;}
void ED_preview_kill_jobs_for_undo(wmWindowManager *,Main *){}
void WM_jobs_kill_all(wmWindowManager *){}
void BLO_main_validate_libraries(Main *,ReportList *){}
void BKE_callback_exec_id(Main *,int *,int){++pre;}
""" + function(ED, "static void ed_undo_step_pre(") + r"""
bool document_post, restored_post, diverged_post, commit_tab, finish_tab;
void ed_undo_step_post(bContext *,wmWindowManager *,eUndoStepDir,ReportList *){
 ++post;
 document_post=rna_WindowManager_mixar_last_undo_document_get(nullptr);
 restored_post=rna_WindowManager_mixar_last_undo_restored_get(nullptr);
 diverged_post=BKE_undo_tabs_live_diverged();
}
bool ed_undo_tab_walk_refused(...){return false;}
template<class... T> void ed_undo_tab_report_refusal(T...){}
bool tab_attempt(){
 if(commit_tab) BKE_undo_tabs_note_tab_walk();
 return finish_tab;
}
bool BKE_undosys_tab_step_undo(...){return tab_attempt();}
bool BKE_undosys_tab_step_redo(...){return tab_attempt();}
bool BKE_undosys_tab_step_load(...){return tab_attempt();}
UndoStep *BKE_undosys_tab_cursor(UndoStack *s,int){return s->step_active;}
UndoStep *BKE_undosys_step_find_by_name(UndoStack *s,const char *){return s->step_active;}
int BLI_findindex(int *,UndoStep *){return 1;}
UndoStep *BLI_findlink(int *,int){return indexed;}
""" + SYSTEM[SYSTEM.index("bool BKE_undosys_step_load_data("):
             SYSTEM.index("/* -------------------------------------------------------------------- */", SYSTEM.index("bool BKE_undosys_step_redo("))] + body


@pytest.mark.parametrize("attempt", [
    "ed_undo_step_direction(&C,STEP_UNDO,nullptr)",
    "ed_undo_step_direction(&C,STEP_REDO,nullptr)",
    'ed_undo_step_by_name(&C,"test",nullptr)',
    "ed_undo_step_by_index(&C,0,nullptr)",
], ids=["undo", "redo", "name", "index"])
def test_tab_post_after_whole_document(tmp_path, attempt):
    native(tmp_path, operator_probe() + r"""
int main(){
 bContext C;
 UndoStep a{&file},b{&file},c{&file};
 link(a,b);link(b,c);
 UndoStack stack{&c};
 rt.undo_stack=&stack;
 enabled=true;tab=1;indexed=&a;
 assert(ed_undo_step_direction(&C,STEP_UNDO,nullptr,false)==OPERATOR_FINISHED);
 assert(stack.step_active==&b && pre==1 && post==1);
 assert(document_post && restored_post && !diverged_post);
 auto attempt=[&](){return """ + attempt + r""";};
 assert(attempt()==OPERATOR_CANCELLED && pre==2 && post==2);
 assert(!document_post);
 assert(!diverged_post && !restored_post);
 // A committed preload counts even if the target fails and the cursor looks unchanged.
 commit_tab=true;
 attempt();
 assert(pre==3 && post==3 && !document_post && diverged_post && restored_post);
 commit_tab=false;
 assert(attempt()==OPERATOR_CANCELLED && pre==4 && post==4);
 assert(!document_post && diverged_post && !restored_post);
 commit_tab=finish_tab=true;
 assert(attempt()==OPERATOR_FINISHED && pre==5 && post==5);
 assert(!document_post && diverged_post && restored_post);
 // The next document walk must still reset divergence, including after a late refusal.
 assert(ed_undo_step_direction(&C,STEP_UNDO,nullptr,false)==OPERATOR_FINISHED);
 assert(document_post && restored_post && !diverged_post);
 assert(ed_undo_step_direction(&C,STEP_UNDO,nullptr,false)==OPERATOR_FINISHED);
 assert(pre==7 && post==7 && !document_post && !restored_post && !diverged_post);
}
""")


def test_operator_pairs_and_failures(tmp_path):
    native(tmp_path, operator_probe() + r"""
int main(){
 bContext C;
 UndoStep a{&file},b{&file};
 UndoStack stack{&b};
 rt.undo_stack=&stack;
 auto check=[](int result, int status, int count){
   assert(pre==post && warnings==count && result==status);
 };
 check(ed_undo_step_direction(&C,STEP_UNDO,nullptr),OPERATOR_FINISHED,0);
 check(ed_undo_step_direction(&C,STEP_REDO,nullptr),OPERATOR_FINISHED,0);
 link(a,b);
 a.skip=true;
 check(ed_undo_step_by_name(&C,"test",nullptr),OPERATOR_FINISHED,0);
 check(ed_undo_step_by_index(&C,0,nullptr),OPERATOR_FINISHED,0);
 a.skip=false; indexed=&a; fail=true;
 check(ed_undo_step_direction(&C,STEP_UNDO,nullptr),OPERATOR_CANCELLED,1);
 check(ed_undo_step_by_name(&C,"test",nullptr),OPERATOR_CANCELLED,2);
 check(ed_undo_step_by_index(&C,0,nullptr),OPERATOR_CANCELLED,3);
 tab=1;
 check(ed_undo_step_direction(&C,STEP_UNDO,nullptr),OPERATOR_CANCELLED,3);
 check(ed_undo_step_by_name(&C,"test",nullptr),OPERATOR_CANCELLED,3);
 check(ed_undo_step_by_index(&C,0,nullptr),OPERATOR_CANCELLED,3);
 assert(pre==10);
 tab=0;fail=false;
 check(ed_undo_step_direction(&C,STEP_UNDO,nullptr),OPERATOR_FINISHED,3);
 check(ed_undo_step_direction(&C,STEP_REDO,nullptr),OPERATOR_FINISHED,3);
 UndoStep hidden{&file};
 link(a,hidden);link(hidden,b);hidden.skip=true;bad_open=true;
 check(ed_undo_step_direction(&C,STEP_UNDO,nullptr),OPERATOR_CANCELLED,4);
 assert(stack.step_active==&b && pre==13);
}
""")


def test_stroke_runs_stop_at_retired_neighbors(tmp_path):
    """Run Blender's accumulating decoders with a live stroke beside a dead branch."""
    import os
    upstream = Path(os.environ.get("MIXAR_UPSTREAM_DIR", ROOT / "upstream")) / "source/blender"

    def loops(file, prefix):
        path = B / "editors" / file
        text = (path if path.exists() else upstream / "editors" / file).read_text()
        return (function(text, f"static void {prefix}step_decode_undo(") +
                function(text, f"static void {prefix}step_decode_redo("))

    native(tmp_path, r"""
#include <cassert>
#include <initializer_list>
#define BLI_assert assert
constexpr int BKE_UNDOSYS_TYPE_SCULPT=1;
struct bContext {};
struct Depsgraph {};
struct Step {
  Step *prev=nullptr, *next=nullptr;
  int type=1;
  bool is_applied=false, mixar_abandoned=false, mixar_break_before=false; };
struct SculptUndoStep {Step step; int active_color_start=0, active_color_end=0, data=0;};
int active_owner = 0;
struct StrokeOwners {
  StrokeOwners(bContext *, Depsgraph *) {}
  template<typename Apply> bool apply(int owner, Apply swap) {
    assert(!active_owner);
    if (owner < 0) return owner == -1;
    active_owner = owner;
    bool result = swap();
    active_owner = 0; return result;
  }
};
bool restore_list(bContext *, Depsgraph *, int owner) {
  assert(owner == active_owner);
  return owner != 3;
}
using ImageUndoStep=SculptUndoStep;
void set_active_layer(bContext *, int *layer){assert(*layer==0);}
void step_decode_undo_impl(bContext *,Depsgraph *,SculptUndoStep *s){
  assert(active_owner == s->data);
  assert(s->step.is_applied);s->step.is_applied=false;
}
void step_decode_redo_impl(bContext *,Depsgraph *,SculptUndoStep *s){
  assert(active_owner == s->data);
  assert(!s->step.is_applied);s->step.is_applied=true;
}
void image_undosys_step_decode_undo_impl(ImageUndoStep *s){step_decode_undo_impl(nullptr,nullptr,s);}
void image_undosys_step_decode_redo_impl(ImageUndoStep *s){step_decode_redo_impl(nullptr,nullptr,s);}
""" + loops("sculpt_paint/mesh/sculpt_undo.cc", "") + loops("space_image/image_undo.cc", "image_undosys_") + r"""
int main(){
 for(int image=0;image<2;++image) {
  SculptUndoStep a,b,c;
  if (!image) {
    a.data = c.data = 1;
    b.data = 2;
  }
  a.step.next=&b.step; b.step.prev=&a.step; b.step.next=&c.step; c.step.prev=&b.step;
  auto redo=[&]{
    if(image) image_undosys_step_decode_redo(&c); else step_decode_redo(nullptr,nullptr,&c);
  };
  auto undo=[&](SculptUndoStep *s){
    if(image) image_undosys_step_decode_undo(s,false); else step_decode_undo(nullptr,nullptr,s,false);
  };
  if (!image) {
    for (int blocked : {-2, 3}) {
      b.data = blocked;
      redo();
      assert(a.step.is_applied && !b.step.is_applied && c.step.is_applied);
      undo(&c); undo(&a);
    }
    b.data = -1;
    redo();
    assert(a.step.is_applied && b.step.is_applied && c.step.is_applied);
    undo(&a);
    assert(!a.step.is_applied && !b.step.is_applied && !c.step.is_applied);
    b.data = 2;
  }
  redo();
  assert(a.step.is_applied && b.step.is_applied && c.step.is_applied);
  undo(&a);
  assert(!a.step.is_applied && !b.step.is_applied && !c.step.is_applied);
  b.step.mixar_abandoned=true; b.active_color_end=1;
  redo();
  assert(!a.step.is_applied && !b.step.is_applied && c.step.is_applied);
  undo(&c);
  a.step.is_applied=b.step.is_applied=true;
  undo(&a);
  assert(!a.step.is_applied && b.step.is_applied);
  // Same boundary after physically unlinking the dead stroke.
  a.step.next=&c.step; c.step.prev=&a.step; c.step.mixar_break_before=true;
  a.active_color_end=1;
  redo();
  assert(!a.step.is_applied && c.step.is_applied);
  undo(&c);
  a.step.is_applied=c.step.is_applied=true;
  undo(&a);
  assert(!a.step.is_applied && c.step.is_applied);
 }
}
""")


def test_empty_probe_releases_arena(tmp_path):
    source = (B / "blenkernel/intern/undo_tabs_partial.cc").read_text()
    native(tmp_path, r"""
#include <cassert>
struct MemFile { struct { bool first() const {return false;} } chunks; bool shared_storage, probe_arena; };
struct PartialState { MemFile probe{}; int headers{}; int *live_owners{}; } g_partial;
struct UndoProfile { void mark(const char *) {} };
int releases = 0;
void BLO_undo_release_live(MemFile *file, int &) { assert(file->probe_arena); ++releases; }
void BKE_undo_owner_map_free(int *) { assert(false); }
""" + function(source, "void BKE_undo_tabs_partial_end()") + r"""
int main() { g_partial.probe.probe_arena = true; BKE_undo_tabs_partial_end(); assert(releases == 1); }
""")
