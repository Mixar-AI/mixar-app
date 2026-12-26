/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-3.0-or-later */

#include <algorithm>
#include <atomic>
#include <cassert>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <memory>
#include <ranges>
#include <string>
#include <thread>
#include <unordered_map>
#include <unordered_set>
#include <vector>

struct IndexRange {
  int64_t a, n;
  IndexRange(int64_t size) : a(0), n(size) {}
  IndexRange(int64_t start, int64_t size) : a(start), n(size) {}
  int64_t start() const {return a;}
  int64_t size() const {return n;}
  auto indices() const {return std::views::iota(a, a+n);}
  auto begin() const {return indices().begin();}
  auto end() const {return indices().end();}
};
namespace threading {
template<typename F> void isolate_task(F f) {f();}
template<typename F> void parallel_for(IndexRange r, int64_t grain, F f) {
  std::vector<std::thread> workers;
  for (int64_t end=r.size(); end>0; end-=grain) {
    workers.emplace_back(f,IndexRange(std::max<int64_t>(0,end-grain), std::min(grain,end)));
  }
  for(auto &t:workers) t.join();
}
}
template<class T> struct Span {
  const T *p;
  int64_t n;
  auto begin() const {return p;}
  auto end() const {return p+n;}
  int64_t size() const {return n;}
  T operator[](int64_t i) const {return p[i];}
  Span slice(int64_t first,int64_t count) const {return {p+first,count};}
};
template<class T> struct Vector : std::vector<T> {
  Span<T> as_span() const {return {this->data(),int64_t(this->size())};}
};
template<class T> struct Array : std::vector<T> {
  explicit Array(int64_t slots) : std::vector<T>(slots) {
    // Even the 4096-ID batch allocates one result per 128 IDs.
    assert(slots <= 32);
  }
};
struct IDProperty {
  int type, subtype;
  struct {std::vector<IDProperty> group;} data;
};
enum {IDP_IDPARRAY=1, IDP_ARRAY, IDP_GROUP, ID_OB, ID_ME, ID_GR};
struct Empty {bool is_empty() const {return true;}};
struct ID {
  unsigned session_uid;
  int kind=ID_OB;
  int lib=0,asset_data=0,library_weak_reference=0,override_library=0,adt=0,pose=0;
  int mpath=0,pd=0,soft=0,rigidbody_object=0,rigidbody_constraint=0,iuser=0;
  int preview=0,lightgroup=0,light_linking=0,lightprobe_cache=0,importer=0;
  Empty constraints,particlesystem,modifiers,shader_fx,pc_ids,exporters;
  int runtime=1;
  struct {
    int runtime=1;
    const auto &wrap() const {return *this;}
    bool lookup(const char *) const {return false;}
    int count() const {return 4;}
  } attribute_storage;
  struct {int external=0,totlayer=0;} vert_data,edge_data,face_data,corner_data;
  IDProperty *properties=nullptr,*system_properties=nullptr;
  int id_type() const {return kind;}
};
using Object=ID; using Collection=ID; using Mesh=ID;
template<class T> T id_cast(const ID &id){return id;}
#include "write_ranges.hh"
struct LargeBHead8 {int code, SDNAnr; uint64_t old; int64_t len,nr;};
template<class K,class V> struct Map: std::unordered_map<K,V> {
  bool add(K k,V v) {return this->emplace(k,v).second;}
  void clear_and_keep_capacity() {this->clear();}
  const V *lookup_ptr(K k) const {
    auto i=this->find(k);
    return i==this->end()?nullptr:&i->second;
  }
  template<class F> V lookup_or_add_cb(K k,F f) {
    if(auto v=lookup_ptr(k)) return *v;
    return (*this)[k]=f();
  }
};
namespace dna::pointers {
struct Pointer {int offset;};
struct PointersInDNA {
  int size_in_bytes=0;
  struct : std::vector<Pointer> { bool is_empty() const {return true;} } pointers;
  const auto &get_for_struct(int) const {std::abort();return *this;}
};
}
#include "snapshot_remap.hh"
struct WriteWrap;
struct WriteData {
  int sdna=0;
  struct {
    decltype(SnapshotRemap::layouts) sdna_pointers;
    Map<const void *,uint64_t> pointer_map;
    uint64_t next_id_hint=0;
    std::unordered_set<uint64_t> used;
  } stable_address_ids;
  std::string filepath;
  WriteWrap *ww;
  bool debug_dst=false;
  struct {bool critical_error=false;} validation_data;
};
#include "snapshot_tokens.hh"
struct Info {void add_user() const {}};
using ImplicitSharingInfo=Info;
template<class T=Info> struct ImplicitSharingPtr {
  const T *p=nullptr;
  operator bool() const {return p;}
  const T *get() const {return p;}
};
struct WriteWrap {
  bool use_buf=true,user_save=true,is_snapshot=false,numeric_array=false,packed_id=false;
  MeshKeys mesh_keys;
  bool native_recovery=false;
  uint64_t requested=0;
  bool range_output=false;
  const void *range_array=nullptr;
  size_t range_bytes=0;
  DiskTokens *tokens=nullptr;
  const void *packed_data=nullptr;
  const Info *packed_owner=nullptr;
  size_t packed_size=0;
  std::unique_ptr<SnapshotRemap> remap;
  virtual bool open(const char *) {return true;}
  virtual bool close() {return true;}
  virtual bool write(const void *,size_t)=0;
};
#include "snapshot_stream.hh"

static const auto ui=std::this_thread::get_id();
bool BLI_thread_is_main() {return ui==std::this_thread::get_id();}
int BLI_task_scheduler_num_threads() {return 4;}
double BLI_time_now_seconds(){return 0;}
void DNA_struct_find_with_alias(int,const char *){}
#define SYSTEM_SUPPORTS_WRITING_FILE_VERSION_1 true
#define USER_DEVELOPER_TOOL_TEST(...) false
bool verify=false,corrupt=false;
namespace undo_encode { bool enabled(const char *) {return verify;} }
int on_ui=0;
std::atomic<int> workers=0;
uint64_t get_address_id_int(WriteData &wd,const void *p) {
  if(!p)return 0;
  if(wd.ww->tokens)return wd.ww->tokens->lookup(p);
  if(wd.ww->remap)return reinterpret_cast<uint64_t>(p);
  auto &m=wd.stable_address_ids;
  return m.pointer_map.lookup_or_add_cb(p,[&]{
    while(!m.used.insert(++m.next_id_hint).second) {}
    return m.next_id_hint;
  });
}
void mywrite(WriteData *wd,const void *p,size_t len) {
  wd->ww->requested+=len;
  if(!wd->ww->write(p,len))wd->validation_data.critical_error=true;
}
void write_id(WriteData *wd,ID *id) {
  if(BLI_thread_is_main())++on_ui;
  else {assert(!id->adt);++workers;}
  wd->stable_address_ids.next_id_hint=id->session_uid%23;
  DiskTokens *plan=wd->ww->tokens;
  SnapshotRemap *remap=wd->ww->remap.get();
  const uint64_t next=0x10000+id->session_uid;
  uint64_t data[]={0, next+1, next%37+1, next+1};
  // Stack descriptor reused across IDs. Force repeated and forward references.
  if(id->id_type()==ID_ME){
    int temp[2]{};
    auto &keys=wd->ww->mesh_keys;
    keys.uid=id->session_uid;
    assert(keys.record(temp) && keys.record(temp+1));
    assert(keys.key(temp)!=keys.key(temp+1));
    data[1]=data[3]=reinterpret_cast<uint64_t>(keys.key(temp));
    data[2]=reinterpret_cast<uint64_t>(keys.key(temp+1));
    keys.clear();
  }
  for(size_t i=0;i<4;i++) {
    data[i]=get_address_id_int(*wd,reinterpret_cast<void *>(data[i]));
    if(plan) plan->field(reinterpret_cast<void *>(data[i]),sizeof(LargeBHead8)+8*i);
  }
  LargeBHead8 head{5,0,get_address_id_int(*wd,reinterpret_cast<void *>(next)),32,1};
  if(plan) plan->field(reinterpret_cast<void *>(head.old),offsetof(LargeBHead8,old));
  if(remap) remap->headers.push_back(remap->copied|SnapshotRemap::array_bit);
  if(corrupt && !BLI_thread_is_main())head.code++;
  mywrite(wd,&head,sizeof(head));
  mywrite(wd,data,sizeof(data));
  char raw=char(id->session_uid);
  mywrite(wd,&raw,1);
}
#include "write_disk_parallel.hh"

std::vector<char> bytes(BlendSnapshot &stream) {
  assert(stream.flatten());
  assert(stream.remap->apply(stream));
  std::vector<char> result;
  for(auto &chunk:stream.chunks) result.insert(result.end(),chunk.data,chunk.data+chunk.size);
  return result;
}
int main() {
  std::vector<ID> storage(4097);
  Vector<ID *> ids;
  for(unsigned i=0;i<storage.size();i++) {
    storage[i].session_uid=i+1;
    if(i>2048) storage[i].kind=ID_ME;
    ids.push_back(&storage[i]);
  }
  storage[2048].adt=1;
  for(bool snapshot:{true,false}) {
    WriteData a{},b{};
    disk_encode::DiskPart serial(a,true),parallel(b,true);
    BlendSnapshot whole,joined;
    whole.remap=std::make_unique<SnapshotRemap>();
    joined.remap=std::make_unique<SnapshotRemap>();
    a.ww=&serial;b.ww=&parallel;
    if(snapshot) {a.ww=&whole;b.ww=&joined;}
    else {
      a.stable_address_ids.pointer_map[reinterpret_cast<void *>(42)]=500000;
      b.stable_address_ids=a.stable_address_ids;
    }
    for(auto id:ids)write_id(&a,id);
    on_ui=0; workers=0;
    disk_encode::local_ids(b,ids);
    assert(!b.validation_data.critical_error && on_ui==1 && workers==4096);
    if(snapshot) assert(bytes(whole)==bytes(joined));
    else {
      assert(serial.data==parallel.data && serial.calls==parallel.calls);
      assert(a.stable_address_ids.pointer_map==b.stable_address_ids.pointer_map);
      assert(a.stable_address_ids.next_id_hint==b.stable_address_ids.next_id_hint);
    }
    verify=true;
    WriteData oracle{};
    disk_encode::DiskPart check(oracle,true);
    BlendSnapshot tested;
    tested.remap=std::make_unique<SnapshotRemap>();
    oracle.ww=&check;
    if(snapshot) oracle.ww=&tested;
    disk_encode::local_ids(oracle,ids);
    assert(!oracle.validation_data.critical_error);
    verify=false;
  }
  assert(BlendSnapshot::resident==0);
  {
    // A single large mesh used to invalidate all 128 IDs in its range.
    WriteData parent{};
    BlendSnapshot output;
    output.remap=std::make_unique<SnapshotRemap>();
    parent.ww=&output;
    std::vector<char> raw(6<<20,'g');
    BlendSnapshot scratch;
    scratch.scratch=true;
    scratch.remap=std::make_unique<SnapshotRemap>();
    assert(scratch.write(raw.data(),raw.size()));
    scratch.remap->headers.assign(90000,0);
    const auto *headers=scratch.remap->headers.data();
    assert(output.adopt(scratch));
    assert(output.remap->headers.empty() && output.segments[0].headers.data()==headers);
    std::atomic<uint64_t> budget{1024};
    scratch.remaining=&budget;
    assert(!scratch.write(raw.data(),raw.size()) && scratch.full);
    disk_encode::DiskPart disk(parent);
    disk.numeric_array=true;
    disk.range_array=raw.data();
    disk.range_bytes=raw.size();
    assert(disk.write(raw.data(),raw.size()));
    assert(disk.data.empty() && disk.calls[0].array==raw.data());
    assert(!disk.calls[0].owner);
  }
  verify=corrupt=true;
  WriteData fail{};
  BlendSnapshot stream;
  stream.remap=std::make_unique<SnapshotRemap>();
  fail.ww=&stream;
  disk_encode::local_ids(fail,ids);
  assert(fail.validation_data.critical_error);
}
