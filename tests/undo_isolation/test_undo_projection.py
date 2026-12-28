# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[2]
native = runpy.run_path(str(ROOT / "tests/test_outliner_delta.py"))["run_cpp"]


def test_object_chunk_needs_both_live_slot_arrays(tmp_path):
    helper = ROOT / "src/source/blender/blenloader/intern/write_undo_object.hh"
    native(tmp_path, r"""
#include <cassert>
#include <cstring>
#include <cstdint>
#include <string>
#define SYSTEM_SUPPORTS_WRITING_FILE_VERSION_1 true
#define USER_DEVELOPER_TOOL_TEST(a,b) false
constexpr int ID_OB=11, BLO_CODE_DATA=19, OB_MODE_EDIT=1;
struct ID {
  int session_uid=7, properties=0, system_properties=0, library_weak_reference=0;
  int recalc_up_to_undo_push=0, recalc_after_undo_push=0;
  int id_type() const {return ID_OB;}
};
struct Object {
  ID id; int mode=0, totcol=1, value=0;
  void *runtime=nullptr; void **mat=nullptr; char *matbits=nullptr;
};
struct BLO_Write_IDBuffer {
  Object copy;
  BLO_Write_IDBuffer(ID &id,bool,bool):copy(*reinterpret_cast<Object *>(&id)){}
  ID *get(){return &copy.id;}
};
template<class T> T id_cast(ID &id){return reinterpret_cast<T>(id);}
struct BlendWriter { static void sanitize_id(ID &,bool){} };
struct WriteData {struct {size_t max_size=4096,chunk_size=2048;} buffer;};
struct BHead {int code,SDNAnr;const void *old;int64_t len,nr;};
namespace dna {template<class T> int sdna_struct_id_get(){return 22;}}
struct MemFileChunk {
  void *next=nullptr,*prev=nullptr;const char *buf;size_t size;
  bool is_identical=false,is_identical_future=false;int id_session_uid=7;
};
template<class T> T *MEM_new(const char *,const T &value){return new T(value);}
void BLI_addtail(MemFileChunk **list,MemFileChunk *c){*list=c;}
namespace undo_encode {
struct Result {
  MemFileChunk *reference;
  bool direct=true,equal=false,valid=false;
  struct {MemFileChunk *chunks=nullptr;size_t size=0;} file;
};
}
#include "SAMPLE"
using blender::UndoSample;
#include "HELPER"
int main(){
  Object ob{};
  int a,b;
  void *slot=&a;
  char bit=1;
  ob.mat=&slot;ob.matbits=&bit;
  std::string bytes;
  auto append=[&](BHead h){
    bytes.append(reinterpret_cast<char *>(&h),sizeof(h));
    bytes.append(static_cast<const char *>(h.old),h.len);
  };
  append({ID_OB,22,&ob,sizeof(ob),1});
  append({BLO_CODE_DATA,0,&slot,sizeof(slot),1});
  append({BLO_CODE_DATA,0,&bit,1,1});
  MemFileChunk ref{nullptr,nullptr,bytes.data(),bytes.size()};
  auto matches=[&](bool probe=true){
    undo_encode::Result r{&ref};
    return undo_encode::reuse_object({},ob.id,r,probe);
  };
  ob.runtime=&a;ob.mode=OB_MODE_EDIT;
  assert(matches());
  slot=&b;assert(!matches());slot=&a;
  bit=0;assert(!matches());bit=1;
  ob.value++;assert(!matches());ob.value--;
  ob.id.recalc_up_to_undo_push=3;assert(!matches() && matches(false));
  ob.id.recalc_up_to_undo_push=0;
  ob.id.properties=1;assert(!matches());ob.id.properties=0;
  ob.id.library_weak_reference=1;assert(!matches());ob.id.library_weak_reference=0;
  ref.next=&ref;assert(!matches());ref.next=nullptr;
  --ref.size;assert(!matches());++ref.size;
  undo_encode::Result r{&ref,false};
  assert(undo_encode::reuse_object({},ob.id,r,false));
  assert(r.file.chunks!=&ref && r.file.chunks->buf==ref.buf);
  assert(r.file.size==sizeof(ref) && r.file.chunks->is_identical && !ref.is_identical_future);
  delete r.file.chunks;
}
""".replace("HELPER", helper.as_posix()).replace(
        "SAMPLE", (ROOT / "src/source/blender/blenkernel/BKE_undo_sample.hh").as_posix()))
