# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

from pathlib import Path
p=Path(__file__).resolve().parents[2]
s=(p/'tests/checkpoints/snapshot_parallel.cc').read_text().split('void mywrite(')[0]
w=(p/'src/source/blender/blenloader/intern/writefile.cc').read_text()
s=s.replace('struct WriteData {', '''
struct MemFileChunk {unsigned id_session_uid=0;};
struct MemFile {size_t size=0; struct UndoHeaderPages *pages=nullptr;};
struct MemFileWriteData {
  MemFileChunk *reference_current_chunk=nullptr;
  MemFile *reference_memfile=nullptr, *written_memfile=nullptr;
};
struct UndoHeaderPages {
  static void open(MemFileWriteData &, unsigned) {assert(false && "no reference file");}
};
struct WriteData {
  bool use_memfile=false;
  MemFileWriteData mem;
  struct {unsigned char* buf=nullptr; size_t used_len=0,max_size=2097152,chunk_size=1048576;} buffer;
''', 1).replace('bool use_buf=true,','bool compressing=false; const Info* frame_owner=nullptr; bool use_buf=true,')
s+='''
#include <climits>
#define BLI_assert_msg(...) ((void)0)
#define BLI_assert(...) ((void)0)
namespace undo_encode {
// No live comparison dictionary in the large-write fixture.
bool omit_removed_payload(WriteData &, size_t) {return false;}
bool skip_removed_copy(const WriteData &) {return false;}
size_t removed_prefix(const WriteData &, size_t n) {return n;}
bool borrow_pinned(WriteData &, const void *, size_t) {return false;}
void *restored_file=nullptr;
constexpr size_t restored_limit=0;
struct Capture {
  static bool overflow(WriteData &) {return false;}
  static bool compare(WriteData &, const void *, size_t) {return false;}
};
struct Probe {static MemFileChunk *reference(WriteData &, MemFileChunk &) {return nullptr;}};
}
size_t mem_received=0;
template<class T> void BLO_memfile_chunk_add(T*,const char*,size_t n){assert(n<=INT_MAX);mem_received+=n;}
struct BHead {int code, SDNAnr; const void* old; int64_t len,nr;}; constexpr int SDNA_RAW_DATA_STRUCT_INDEX=0;
#define BLI_STATIC_ASSERT(...)
bool write_at_address_validate(WriteData*,int,const void*){return true;}
auto get_address_id(WriteData &w,const void* a){return reinterpret_cast<const void*>(get_address_id_int(w,a));}
void write_raw_data_in_debug_file(WriteData*,size_t,const void*,const void*){}
'''
s+=w[w.index('static void writedata_do_write('):w.index('static void writedata_free(')]
s+=w[w.index('static void mywrite_flush('):w.index(' * BeGiN initializer')].rsplit('/**',1)[0]
s+='''
void write_bhead(WriteData* wd,BHead bh){
 if(wd->ww->tokens)wd->ww->tokens->offsets.push_back(wd->ww->tokens->position+8);
 mywrite(wd,&bh,sizeof bh);
}
'''
s+=w[w.index('static void writedata(\n'):w.index('static void writedata(WriteData *wd, const int filecode, const size_t len')]
s+='''
constexpr size_t length=1ull<<31;
bool omit=false;
std::unique_ptr<char[]> raw(new char[length]);
void write_id(WriteData *wd,ID *id) {
 if(id->session_uid!=1) return;
 wd->ww->numeric_array=true;
 wd->ww->range_array=raw.get();
 wd->ww->range_bytes=length;
 writedata(wd,1,raw.get(),length,raw.get());
 if(omit && wd->ww->range_output)++wd->ww->requested;
}
#include "write_disk_parallel.hh"
struct Sink: WriteWrap {
 size_t received=0;
 bool write(const void*,size_t n) override {received+=n; return true;}
};
int main(){
 std::vector<ID> storage(2048);
 Vector<ID*> ids;
 for(unsigned i=0;i<storage.size();++i){
  storage[i].session_uid=i+1;storage[i].kind=ID_ME;ids.push_back(&storage[i]);
 }
 for(bool buffered:{false,true}){
  Sink sink; WriteData file{}, mem{};file.ww=&sink;mem.use_memfile=true;
  std::vector<unsigned char> buf(mem.buffer.max_size);
  for(auto *w:{&mem,&file}){
    if(buffered)w->buffer.buf=buf.data();
    mywrite(w,raw.get(),length);
    mywrite_flush(w);
    assert(!w->validation_data.critical_error);
  }
  assert(mem_received==length && sink.received==length);
  mem_received=0;
 }
 for(bool parallel:{false,true}){
  Sink sink; WriteData wd{};wd.ww=&sink;
  std::vector<unsigned char> buf(wd.buffer.max_size);
  wd.buffer.buf=buf.data();
  if(parallel)disk_encode::local_ids(wd,ids);
  else for(ID *id:ids)write_id(&wd,id);
  mywrite_flush(&wd);
  printf("parallel=%d bytes=%zu expected=%zu critical_error=%d\\n",parallel,sink.received,length+32,int(wd.validation_data.critical_error));
 }
 omit=true;
 Sink bad; WriteData wd{};wd.ww=&bad;
 disk_encode::local_ids(wd,ids);
 assert(wd.validation_data.critical_error && bad.received==0);
}
'''
Path('check_large.cc').write_text(s)
