# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
import os
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
B = ROOT / 'src/source/blender'
O = B / 'editors/space_outliner'
U = Path(os.environ.get('MIXAR_UPSTREAM_DIR', ROOT / 'upstream')) / 'source/blender'


def function(source, signature):
    a = source.index(signature)
    return source[a:source.index('\n}', a)+2]


def run_cpp(tmp_path, code):
    cc = os.environ.get('CXX') or shutil.which('cl') or shutil.which('clang++') or shutil.which('g++')
    if not cc:
        pytest.skip("C++ compiler required")
    exe = tmp_path / 'test.exe'
    (tmp_path / 'test.cc').write_text(code)
    args = (['/EHsc', '/std:c++17', 'test.cc', f'/Fe:{exe}'] if Path(cc).stem.lower() == 'cl'
            else ['-std=c++17', 'test.cc', '-o', str(exe)])
    subprocess.run([cc, *args], cwd=tmp_path, check=True)
    subprocess.run([exe], cwd=tmp_path, check=True)


def test_randomized_selection_against_pinned_sync(tmp_path):
    pinned = U / 'editors/space_outliner/outliner_sync.cc'
    if not pinned.exists():
        pytest.skip('requires pinned upstream')
    code = (ROOT / 'tests/native/outliner_delta.cc').read_text()
    collector = function(pinned.with_name('outliner_tools.cc').read_text(),
                         'static TreeTraversalAction outliner_collect_objects_to_delete(')
    replay = (ROOT / 'tests/native/outliner_unreported.inc').read_text()
    code = code.replace('int main()', replay.replace('// DELETE_COLLECTOR', collector) + '\nint main()')
    header = (O / 'outliner_intern.hh').read_text()
    code = code.replace('// INDEX', function(header, 'struct MixarTree {') + ';\n' +
                        function(header, 'inline TreeElement *mixar_reveal_target('))
    sync = (O / 'outliner_sync_from_scene.inc').read_text()
    assert 'mixar_check_bases(*index, *tvc.view_layer)' in sync
    assert 'mixar_snapshot_bases(*index, *tvc.view_layer)' in sync
    methods = []
    for sig, name in [('static void outliner_select_sync_from_object(', 'upstream_object'),
                      ('static void outliner_sync_selection_to_outliner(', 'upstream_sync')]:
        methods.append(function(sync, sig))
        methods.append(function(pinned.read_text(), sig)
                       .replace('outliner_select_sync_from_object', 'upstream_object')
                       .replace('outliner_sync_selection_to_outliner', 'upstream_sync'))
    methods.append((O / 'mixar_outliner_sync.inc').read_text())
    methods.append((O / 'mixar_outliner_layout.inc').read_text().split('static void mixar_select_layout')[0])
    methods.append((O / 'mixar_outliner_delta.inc').read_text())
    methods.append((O / 'mixar_outliner_icons.inc').read_text())
    methods.append(function((O / 'outliner_draw_icons.inc').read_text(),
                            'static void outliner_set_subtree_coords('))
    edit = pinned.with_name('outliner_edit.cc').read_text()
    for sig in ('void outliner_set_coordinates(', 'static bool outliner_open_back(',
                'static void outliner_show_active(SpaceOutliner *space_outliner,\n                                 ARegion *region,\n                                 TreeElement *te,\n                                 ID *id)\n{',
                'void outliner_scroll_to_active('):
        methods.append(function(edit, sig))
    methods.insert(-1, function(pinned.with_name('outliner_utils.cc').read_text(),
                                'void outliner_scroll_view('))
    run_cpp(tmp_path, code.replace('// METHODS', '\n'.join(methods)))


def test_grease_pencil_negative_proof(tmp_path):
    draw = (B / 'draw/intern/draw_context.cc').read_text()
    funcs = '\n'.join(function(draw, sig) for sig in (
        'static bool gpencil_any_exists(', 'static bool mixar_can_generate_gp(',
        'static bool depsgraph_contains_visible_grease_pencil_geometry(',
        'bool DRW_render_check_grease_pencil('))
    run_cpp(tmp_path, r"""
#include <cassert>
#include <cstdint>
#include <vector>
using std::size_t;
enum {ID_NT, ID_GP, ID_GD_LEGACY, ID_OB, NTREE_GEOMETRY, OB_GREASE_PENCIL,
      OB_VISIBLE_SELF=1, DAG_EVAL_RENDER=2};
namespace blender::bke {struct GeometryComponent{enum class Type {GreasePencil};};}
struct ID {int type_id=ID_OB;int id_type()const{return type_id;}};
struct Runtime{uint16_t contained_geometry_types=0;} runtime;
struct Object : ID {int type=0;Runtime *runtime;};
struct View3D {};
struct bNodeTree {int type;};
struct Main {std::vector<bNodeTree> nodetrees;} main_data;
Main *G_MAIN=&main_data;
struct Depsgraph {bool exists[4]={};};
struct Mixar_StallScope {Mixar_StallScope(const char *,const char *) {}};
bool gpencil_object_is_excluded(View3D *){return true;}
bool DEG_id_type_any_exists(Depsgraph *g,int type){return g->exists[type];}
bool main_thread=true;
bool BLI_thread_is_main(){return main_thread;}
Main *DEG_get_bmain(Depsgraph *){assert(main_thread);return G_MAIN;}
bool DEG_is_active(Depsgraph *){return true;}
bool DEG_is_fully_evaluated(Depsgraph *){return true;}
int visits=0, resolves=0;
Object ob;
template<class Fn> void DEG_foreach_ID(Depsgraph *, Fn fn){
 for(int i=0;i<60000;++i){++visits;fn(&ob);}
}
const ID *DEG_get_evaluated_id(Depsgraph *,const ID *id){++resolves;return id;}
int BKE_object_visibility(const Object *,int){return 1;}
""" + funcs + r"""
int main(){
 Depsgraph graph;
 ob.runtime=&runtime;
 View3D excluded;
 assert(!DRW_render_check_grease_pencil(&graph,nullptr));
 graph.exists[ID_NT]=true;
 G_MAIN->nodetrees.push_back({0});
 assert(!DRW_render_check_grease_pencil(&graph,&excluded));
 assert(!visits && !resolves);
 graph.exists[ID_GP]=true;
 assert(DRW_render_check_grease_pencil(&graph,nullptr) && !visits);
 graph.exists[ID_GP]=false;
 G_MAIN->nodetrees.push_back({NTREE_GEOMETRY});
 runtime.contained_geometry_types=1;
 assert(DRW_render_check_grease_pencil(&graph,&excluded));
 assert(visits==60000 && resolves==1);
 runtime.contained_geometry_types=0;
 assert(!DRW_render_check_grease_pencil(&graph,nullptr));
 main_thread=false;
 assert(mixar_can_generate_gp(&graph));
}
""")


def test_ordered_siblings_and_stable_ties(tmp_path):
    tree = (O / 'outliner_tree.cc').read_text() + (O / 'outliner_tree_sort.inc').read_text()
    methods = tree[tree.index('struct tTreeSort {'):tree.index('struct OutlinerSortMaps {')]
    sorter = function(tree, 'static void outliner_sort(')
    run_cpp(tmp_path, r"""
#include <algorithm>
#include <cassert>
#include <cstring>
#include <optional>
#include <string>
#include <vector>
enum {ID_OB=9, TE_CHILD_NOT_IN_COLLECTION=64, TSE_SOME_ID=0,TSE_DEFGROUP,TSE_ID_BASE,
 TSE_BONE,TSE_EBONE,TSE_POSE_CHANNEL,TSE_BONE_COLLECTION_BASE};
template<class ...T> bool ELEM(int a,T... b){return ((a==b)||...);}
template<class T> using Vector=std::vector<T>;
struct ID {};
struct TreeStoreElem {int type=0;};
struct TreeElement;
int relinks=0, comparisons=0;
template<class T> struct ListBaseT {
 std::vector<T *> rows;
 struct It {
    T **p;
    T &operator*(){return **p;}
    void operator++(){++p;}
    bool operator!=(It o){return p!=o.p;}
 };
 It begin(){return {rows.data()};}
 It end(){return {rows.data()+rows.size()};}
 int count(){return rows.size();}
 T* first(){return rows.empty()?nullptr:rows.front();}
 T* last(){return rows.empty()?nullptr:rows.back();}
 void clear_no_delete(){rows.clear();}
};
struct TreeElement {ListBaseT<TreeElement> subtree; TreeStoreElem store;
 const char *name;short idcode=ID_OB;int flag=0;};
#define TREESTORE(te) (&(te)->store)
void BLI_addtail(ListBaseT<TreeElement>*lb, TreeElement *te){++relinks;lb->rows.push_back(te);}
int BLI_strcasecmp_natural(const char *a,const char *b){++comparisons;return strcmp(a,b);}
bool outliner_treesort_tiebreak(bool a,const char*x,bool b,const char*y){
 return a!=b ? !a : a && BLI_strcasecmp_natural(x,y)<0;
}
""" + methods + sorter + r"""
int main(){
 ListBaseT<TreeElement> list;
 std::vector<TreeElement> items(30000);
 std::vector<std::string> names;
 for(int i=0;i<30000;++i)names.push_back(std::to_string(100000+i/2));
 for(int i=0;i<30000;++i){
   items[i].name=names[i].c_str();
   list.rows.push_back(&items[i]);
 }
 outliner_sort(&list);
 assert(!relinks && comparisons==29999);
 std::reverse(list.rows.begin(),list.rows.end());
 items[110].flag=TE_CHILD_NOT_IN_COLLECTION;
 auto expected=list.rows;
 std::stable_sort(expected.begin(),expected.end(),[](auto a,auto b){
   return treesort_alpha_ob({a,nullptr,a->name,a->idcode},{b,nullptr,b->name,b->idcode});
 });
 outliner_sort(&list);
 assert(list.rows==expected && relinks==30000);
}
""")


def test_edit_selection_membership_and_first_base(tmp_path):
    engine = (B / 'draw/engines/select/select_engine.cc').read_text()
    assert 'sel_ctx.base_index(ob) < 0' in engine
    header = (B / 'draw/DRW_select_buffer.hh').read_text()
    create = function((B / 'draw/intern/draw_select_buffer.cc').read_text(),
                      'void DRW_select_buffer_context_create(')
    context = header[header.index('struct SELECTID_Context {'):header.index('  /** Map of the selectable')]
    run_cpp(tmp_path, r"""
#include <cassert>
#include <unordered_map>
#include <vector>
struct Object {};
struct Base {Object *object;};
struct Depsgraph {};
struct float4x4 {static float4x4 zero(){return {};}};
Object *DEG_get_evaluated(Depsgraph *,Object *ob){return ob;}
int comparisons=0, lookups=0;
template<typename T> struct Vector : std::vector<T> {
 void reinitialize(int size){this->resize(size);}
 int first_index_of_try(T ob) const{
   for(int i=0;i<int(this->size());++i){++comparisons;if((*this)[i]==ob)return i;}
   return -1;
 }
};
template<typename T> struct Span : Vector<T> {
 Vector<int> index_range()const {
   Vector<int> indices;
   for(int i=0;i<int(this->size());++i)indices.push_back(i);
   return indices;
 }
};
template<typename K,typename V> struct Map : std::unordered_map<K,V>{
 bool is_empty() const{return this->empty();}
 void add(K k,V v){this->emplace(k,v);}
 V lookup_default(K k,V v)const{
   ++lookups;
   auto it=this->find(k);return it==this->end()?v:it->second;
 }
};
""" + context + r"""
 short select_mode;
 float4x4 persmat;
} ctx;
SELECTID_Context *DRW_select_engine_context_get(){return &ctx;}
""" + create + r"""
int main(){
 std::vector<Object> objects(30001);
 std::vector<Base> bases(30000);
 Span<Base *> selection;
 for(int i=0;i<30000;++i){
   bases[i].object=&objects[i];selection.push_back(&bases[i]);
 }
 selection.push_back(&bases[6]);
 DRW_select_buffer_context_create(nullptr,selection,1);
 for(int i=0;i<30000;++i)assert(ctx.base_index(&objects[i])==i);
 assert(ctx.base_index(&objects.back())==-1);
 assert(comparisons==0 && lookups==30001 && ctx.objects.size()==30001);
 selection.resize(1);
 DRW_select_buffer_context_create(nullptr,selection,1);
 assert(ctx.base_indices.is_empty() && ctx.base_index(&objects[6])==-1);
 assert(ctx.base_index(&objects[0])==0 && comparisons==2);
}
""")


def test_tree_row_storage_and_collection_parenting(tmp_path):
    arena_path = U / 'blenlib/intern/BLI_memarena.cc'
    if not arena_path.is_file():
        pytest.skip('requires pinned upstream')
    arena = arena_path.read_text()
    arena = arena[arena.index('struct MemBuf {'):arena.index('void *BLI_memarena_calloc(')]
    tree = (O / 'outliner_tree.cc').read_text()
    allocation = tree[tree.index('  if (!row_storage_)'):tree.index('  /* add to the visual tree')]
    row = function((O / 'outliner_intern.hh').read_text(), 'struct TreeElement {') + ';'
    assert 'element->~TreeElement();' in tree
    assert 'BLI_memarena_free(row_storage_)' in (O / 'tree/tree_display.hh').read_text()
    build = (O / 'outliner_tree_build.inc').read_text()
    assert 'if (mixar_uses_newid(*space_outliner)) {\n    outliner_clear_newid_from_main' in build
    assert 'if (mixar_uses_newid(space_outliner)) {\n    object_.id.newid' in (
        O / 'tree/tree_element_id_object.cc').read_text()
    view = (U / 'editors/space_outliner/tree/tree_display_view_layer.cc').read_text()
    assert view.count('outliner_make_object_parent_hierarchy(') == 1
    assert 'outliner_make_object_parent_hierarchy(' in view.split(
        'if (space_outliner_.filter & SO_FILTER_NO_COLLECTION) {')[1].split('  else {')[0]
    run_cpp(tmp_path, r"""
#include <cassert>
#include <cstdio>
#include <cstdint>
#include <cstdlib>
#include <memory>
#include <vector>
using uchar=unsigned char;
using uint=unsigned int;
#define BLI_assert assert
#define VALGRIND_CREATE_MEMPOOL(...)
#define VALGRIND_DESTROY_MEMPOOL(...)
#define VALGRIND_MEMPOOL_ALLOC(...)
#define BLI_asan_unpoison(...)
#define BLI_asan_poison(...)
#define BLI_MEMARENA_STD_BUFSIZE ((1<<14)-sizeof(size_t))
int allocated=0, released=0, destroyed=0;
template<typename T> T* MEM_new_zeroed(const char*){++allocated;return static_cast<T*>(calloc(1,sizeof(T)));}
void* MEM_new_zeroed(size_t size,const char*){++allocated;return calloc(1,size);}
void* MEM_new_uninitialized(size_t size,const char*){++allocated;return malloc(size);}
void MEM_delete(void *p){++released;free(p);}
struct AbstractTreeElement {~AbstractTreeElement(){++destroyed;}};
struct TreeStoreElem;
using TreeElementFlag=int;
template<class T> struct ListBaseT{T *first,*last;};
enum {SO_VIEW_LAYER=1,SO_FILTER_NO_COLLECTION=4};
struct SpaceOutliner {int outlinevis,filter;};
""" + arena + row + function(build, 'bool mixar_uses_newid(') + r"""
int main(){
 assert(!mixar_uses_newid({SO_VIEW_LAYER,0}));
 assert(mixar_uses_newid({SO_VIEW_LAYER,SO_FILTER_NO_COLLECTION}));
 assert(mixar_uses_newid({0,0}));
 MemArena *row_storage_=nullptr;
 std::vector<TreeElement *> rows;
 for(int i=0;i<30000;++i){
""" + allocation + r"""
   assert(!te->next && !te->flag && !te->icon_width);
   te->abstract_element=std::make_unique<AbstractTreeElement>();
   rows.push_back(te);
 }
 for(auto *element:rows)element->~TreeElement();
 BLI_memarena_free(row_storage_);
 printf("wrapper allocations %d, payload destructors %d\n",allocated,destroyed);
 assert(destroyed==30000 && allocated==released && allocated<300);
}
""")


def test_value_redraw_rejects_pending_rebuilds_and_filters(tmp_path, monkeypatch):
    monkeypatch.delenv("MIXAR_OUTLINER_RETAIN", raising=False)
    run_cpp(tmp_path, r"""
#include <cassert>
#include <cstring>
#include <cstdlib>
#include <string>
""" + f'#include "{B / "blenlib/BLI_mixar_outliner_stats.hh"}"\n' + r"""
using namespace blender;
#define STREQ(x, y) (std::strcmp(x, y)==0)
enum { SO_VIEW_LAYER=1, SO_FILTER_OB_ALL=0, SO_FILTER_NO_VIEW_LAYERS=1,
       SO_FILTER_NO_COLLECTION=2, SO_TREESTORE_REBUILD=1, SO_TREESTORE_CLEANUP=2,
       RGN_DRAW_NO_REBUILD=4 };
struct Scene { struct { int session_uid=4; } id; };
struct Index { int scene=4; bool layout=true, value_redraw=false; };
struct Runtime {
  struct { Index entry; Index *get(){ return &entry; } } index;
  int do_draw=0;
};
struct SpaceOutliner {
  Runtime *runtime;
  int outlinevis=SO_VIEW_LAYER, filter_state=0, filter=SO_FILTER_NO_VIEW_LAYERS;
  char search_string[2]={};
  int storeflag=0;
};
struct ARegion { Runtime *runtime; };
void ED_region_tag_redraw_no_rebuild(ARegion *r){ r->runtime->do_draw|=RGN_DRAW_NO_REBUILD; }
""" + (O / 'mixar_outliner_restore.inc').read_text() + r"""
int main(){
  Runtime engine;
  ARegion region{&engine};
  SpaceOutliner space{&engine};
  Scene scene;
  auto retain=[&](){return mixar_value_redraw(space, region, &scene);};
  assert(retain() && engine.index.entry.value_redraw && retain());
  engine.do_draw=1;
  assert(!retain() && engine.do_draw==1);
  engine.do_draw=0;
  space.filter_state=1;
  assert(!retain());
  space.filter_state=0;
  space.search_string[0]='q';
  assert(!retain());
  space.search_string[0]=0;
  space.storeflag=SO_TREESTORE_CLEANUP;
  assert(!retain());
  space.storeflag=0;
  scene.id.session_uid++;
  assert(!retain());
}
""")


def test_verified_patch_chain_and_rebind(tmp_path):
    binary = Path(os.getenv("MIXAR_APP", ROOT / "build/Dev/bin/Mixar.app"))
    if binary.suffix == ".app":
        binary = binary / "Contents/MacOS/Mixar"
    if not binary.is_file():
        pytest.skip("requires a Mixar binary")
    env = dict(os.environ, MIXAR_USER_RESOURCES=str(tmp_path), BLENDER_USER_RESOURCES=str(tmp_path),
               MIXAR_OPERATION_HISTORY_DIR=str(tmp_path / "history"), MIXAR_OUTLINER_VERIFY="1",
               MIXAR_OUTLINER_PROFILE="1")
    proc = subprocess.run([binary, "-b", "--factory-startup", "--offline-mode", "--disable-autoexec",
                           "--python-exit-code", "1", "-P", ROOT / "tests/qa/undo_outliner_chain.py"],
                          env=env, capture_output=True, text=True, timeout=120)
    log = proc.stdout + proc.stderr
    assert proc.returncode == 0 and "result=mismatch" not in log, log[-2500:]
    verified = [line for line in log.splitlines() if line.startswith("MIXAR_OUTLINER_REBIND ")]
    assert len(verified) == 2 and all("patches=2" in line for line in verified), log[-2500:]
