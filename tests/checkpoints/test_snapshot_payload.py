# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Compile the production image ownership logic with a controllable encoder."""

import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).parents[2] / "src/source/blender"
WM = ROOT / "windowmanager/intern"


def test_keep_last_complete_paint_and_skip_only_failed_image(tmp_path):
    compiler = shutil.which(os.getenv("CXX", "c++"))
    if not compiler or sys.platform == "win32":
        pytest.skip("requires standalone c++")
    source = (WM / "wm_snapshot_payload.hh").read_text()
    body = source[source.index("static void pack_project("):source.index("    auto pack =")]
    encode = body.index("  static bool encode(")
    body = body[:encode] + """
  static bool encode(Image &image) {
    image.autosave_packedfiles.value = image.pixel;
    image.flag |= IMA_AUTOSAVE_TEMPPACK;
    if (image.pixel == -2) throw std::runtime_error("codec");
    return image.pixel > 0;
  }
""" + body[body.index("\n  }", encode) + 4:] + "  }\n};"
    code = r'''
#include <cassert>
#include <cstring>
#include <vector>
#include <unordered_set>
#include <stdexcept>
#include <cstdint>
#include <utility>
template<class F> struct Defer { F fn; ~Defer(){fn();} };
#define BLI_SCOPED_DEFER(fn) Defer cleanup{fn}
using eImageFormat_ViewsFormat = int;
using eImage_Flag = int;
using NodesModifierBakeTarget = int;
struct NodesModifierBake {int *packed;int bake_target;};
struct ImagePackedFile {};
struct ImageView {};
struct PackedFile {};
struct ReportList {};
template<class T> struct ListBaseT {
  int value=0;
  void clear_no_delete(){value=0;}
  bool is_empty()const{return !value;}
};
struct Image {
  ListBaseT<ImagePackedFile> autosave_packedfiles, packedfiles;
  ListBaseT<ImageView> views;
  int flag=0,views_format=0,pixel=0,source=1,type=0;
  const char *filepath="/image";
  struct {unsigned session_uid;const char *name="IMtest";} id;
};
struct Main {std::vector<Image> images;};
#define BKE_packedfile_pack_all(m,r,v) for(auto &img:(m)->images)BKE_image_clear_autosave(&img)
enum {IMA_SRC_FILE=1,IMA_SRC_GENERATED,IMA_SRC_TILED,IMA_TYPE_R_RESULT,IMA_TYPE_COMPOSITE,
      IMA_AUTOSAVE_TEMPPACK=8,RPT_WARNING};
#define ELEM(x,...) ((x)==1)
#define ID_IS_EDITABLE(x) true
#define BLI_duplicatelist(a,b) *(a)=*(b)
#define BKE_image_free_views(x)
#define BKE_packedfile_free(x)
#define nodes_modifier_packed_bake_free(x)
#define BKE_image_has_filepath(x) true
#define BKE_image_has_packedfile(x) false
#define BKE_image_is_dirty_writable(x,w) (*(w)=true)
int reports_seen=0;
#define BKE_reportf(...) ++reports_seen
void BKE_image_free_packedfiles(Image *i){i->packedfiles.clear_no_delete();}
void BKE_image_clear_autosave(Image *i){i->autosave_packedfiles.clear_no_delete();i->flag&=~8;}
#define BKE_image_packfiles(r,i,p) BKE_image_clear_autosave(i)
''' + body + '''
int main(){
  Main main{{Image{},Image{}}};
  Image &a=main.images[0], &b=main.images[1];
  a.id.session_uid=7;b.id.session_uid=8;
  auto point=[&]{Payload p;p.recovery(main, nullptr);};
  a.pixel=12;b.pixel=9;point();
  assert(a.autosave_packedfiles.value==12 && (a.flag&8));
  a.pixel=-1;b.pixel=10;point();point();
  assert(a.autosave_packedfiles.value==12 && (a.flag&8));
  assert(b.autosave_packedfiles.value==10 && reports_seen==1);
  a.pixel=-2;point();
  assert(a.autosave_packedfiles.value==12 && reports_seen==1);
  a.pixel=14;point();
  {Payload p;p.autopack(main,nullptr);assert(a.autosave_packedfiles.value==14 && (a.flag&8));}
  assert(a.autosave_packedfiles.value==14 && (a.flag&8));
  pack_project(main,nullptr);
  assert(a.autosave_packedfiles.value==14 && (a.flag&8));
  BKE_image_clear_autosave(&a);
  assert(!a.autosave_packedfiles.value && !(a.flag&8));
}
'''
    unit = tmp_path / "payload.cc"
    unit.write_text(code)
    binary = tmp_path / "payload"
    subprocess.run([compiler, "-std=c++20", str(unit), "-o", str(binary)], check=True)
    subprocess.run([str(binary)], check=True, timeout=5)


def _gather_source(writer):
    # The undo inventory shortcut returns before the snapshot walk.
    start = writer.index("static Vector<ID *> gather_local_ids_to_write(")
    return writer[start:writer.index("\n}", start) + 2]


def test_all_recovery_paths_tolerate_bad_keys_and_names():
    loader = ROOT / "blenloader/intern"
    writer = (loader / "writefile.cc").read_text()
    capture = (loader / "write_snapshot.hh").read_text()
    assert "snapshot_valid(" not in writer + capture
    gather = _gather_source(writer)
    assert "critical_error" not in gather
    repair = gather.index("BKE_main_namemap_validate_and_fix(*bmain)")
    assert gather.index("local_ids_to_write.append(&id)") < gather.index("if (duplicate)") < repair
    assert "shape_key.from == nullptr" in gather
    assert "write_file_main_validate_pre(*bmain" in capture
    assert "write_file_main_validate_pre(*mainvar, *params, reports, ww.native_recovery)" in writer


def test_gather_keeps_valid_ids_and_repairs_only_on_conflict(tmp_path):
    compiler = shutil.which(os.getenv("CXX", "c++"))
    if not compiler or sys.platform == "win32":
        pytest.skip("requires standalone c++")
    gather = _gather_source((ROOT / "blenloader/intern/writefile.cc").read_text())
    code = r'''
#include <cassert>
#include <cstdint>
#include <cstdlib>
#include <set>
#include <string>
#include <vector>
enum {ID_LI=1,ID_KE,ID_TAG_RUNTIME};
struct ID {
  std::string name;
  int type=0, us=1, tag=0;
  ID *from=nullptr;
  int id_type(){return type;}
};
using Key=ID;
using IDTypeInfo=int;
using StringRef=std::string;
template<class T> T id_cast(ID &id){return id;}
template<class T> struct Vector:std::vector<T>{void append(T v){this->push_back(v);}};
template<class T> struct Set:std::set<T>{bool add(T v){return this->insert(v).second;}};
struct Main {
  struct {bool first(){return false;}} libraries;
  std::vector<ID> ids;
};
struct WriteData {
  struct {struct {void add(ID*,uint64_t){}} pointer_map;} stable_address_ids;
  struct {bool critical_error=false;} validation_data;
};
struct UndoSample {
  enum Phase {Inventory};
  explicit UndoSample(Phase) {}
};
namespace undo_encode {bool stock(){return false;}}
bool undo_inventory(Main *, Vector<ID *> &){
  std::abort();  // Snapshots must always walk Main, even with the large-file flag.
}
#define MainAllIDsIterator(m) (m).ids
#define ID_IS_LINKED(id) false
#define ID_IS_OVERRIDE_LIBRARY_REAL(id) false
#define BKE_idtype_get_info_from_id(id) nullptr
#define get_stable_pointer_hint_for_id(...) 0
#define get_next_stable_address_id(...) 0
#define UNUSED_VARS_NDEBUG(...)
#define BLI_assert(...)
#define CLOG_ERROR(...)
int repairs=0;
bool BKE_main_namemap_validate_and_fix(Main &m){
  ++repairs;
  m.ids[2].name="OBcube.001";
  return false;
}
''' + gather + r'''
void check_snapshot(bool large){
  Main m;
  m.ids={{"OBcube"},{"KEorphan",ID_KE},{"OBcube"},{"MEgeometry"}};
  WriteData data;
  bool overrides=false;
  for(int pass=0;pass<2;++pass){
    auto ids=gather_local_ids_to_write(&m,false,&data,nullptr,overrides,large);
    assert(!data.validation_data.critical_error && repairs==1);
    assert(ids.size()==3 && ids[0]==&m.ids[0] && ids[1]==&m.ids[2] && ids[2]==&m.ids[3]);
    assert(ids[0]->name!=ids[1]->name);
  }
}
int main(){
  check_snapshot(false);
  repairs=0;
  check_snapshot(true);
}
'''
    unit = tmp_path / "gather.cc"
    unit.write_text(code)
    binary = tmp_path / "gather"
    subprocess.run([compiler, "-std=c++20", str(unit), "-o", str(binary)], check=True)
    subprocess.run([str(binary)], check=True, timeout=5)
