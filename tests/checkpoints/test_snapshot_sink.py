# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Standalone C++ byte sink and native source guards. No Blender executable or build."""

from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).parents[2] / "src/source/blender"
BLO = ROOT / "blenloader/intern"
WM = ROOT / "windowmanager/intern"


def test_capture_uses_disk_serialization_and_checks_pinned_payloads():
    writer = (BLO / "writefile.cc").read_text()
    sink = (BLO / "write_snapshot.hh").read_text()
    assert "ELEM(GS(id->name), ID_IM, ID_VF, ID_SO, ID_VO, ID_LI)" in writer
    shared = writer.split("void BlendWriter::write_shared(")[1]
    assert shared.index("per_id_written_shared_addresses") < shared.index("wrap->packed_id")
    assert "write_file_handle(bmain,snapshot.get(),filepath,nullptr,nullptr" in "".join(sink.split())
    worker = sink.split("static bool snapshot_compress")[1]
    assert "Main" not in worker and "G_MAIN" not in worker and "BKE_" not in worker
    assert "O_EXCL" in worker and "_commit(fd)" in worker and "fsync(fd)" in worker


def test_periodic_capture_gates_and_shutdown():
    wm = (WM / "wm_snapshot_jobs.hh").read_text()
    for guard in ("RV3D_NAVIGATING", "wm_autosave_modal_op_is_passive", "event_queue_check_drag",
                  "ISMOUSE_GESTURE", "is_interface_locked", "WM_JOB_TYPE_OBJECT_BAKE"):
        assert wm.index(guard) < wm.index("flush_edits(bmain)")
    assert wm.index("payload.recovery") < wm.index("BLO_snapshot_capture")
    assert wm.index("wm_agent_bubble_windows_unlink_for_write") < wm.index("BLO_snapshot_capture")
    assert wm.index("wm_agent_bubble_windows_relink_after_write") < wm.index("std::thread([")
    assert wm.index("job.generation != snapshot_generation") < wm.index("BLI_rename_overwrite")
    assert "finish, task, release," in wm and "job->thread.join()" in wm


# Exercise the production sink and seek table against libzstd with minimal
# stand-ins for the file descriptors, ref-count and Blender virtual interface.
PRELUDE = r'''
#include <algorithm>
#include <atomic>
#include <cassert>
#include <chrono>
#include <condition_variable>
#include <mutex>
#include <thread>
#include <system_error>
#include <climits>
#include <cstring>
#include <fcntl.h>
#include <fstream>
#include <memory>
#include <string>
#include <sys/stat.h>
#include <unistd.h>
#include <vector>
#include <zstd.h>
#define ENDIAN_ORDER 1
#define L_ENDIAN 1
#define O_BINARY 0
#define ZSTD_COMPRESSION_LEVEL 3
#define ZSTD_BUFFER_SIZE (1 << 21)
#define BLI_open ::open
#define BLI_delete(p, d, r) ::unlink(p)
struct Info {
  mutable int count = 1;
  void add_user() const { ++count; }
};
template<class T = Info> struct ImplicitSharingPtr {
  std::shared_ptr<const T> ptr;
  ImplicitSharingPtr() = default;
  void reset() {ptr.reset();}
  operator bool() const { return bool(ptr); }
  explicit ImplicitSharingPtr(const T *p) : ptr(p, [](auto *p) { --p->count; }) {}
};
struct SnapshotRemap {
  size_t copied = 0;
  std::vector<uint64_t> headers;
  template<class T> bool apply(T &, const std::atomic<bool> *) {return true;}
};
class WriteWrap {
 public:
  std::unique_ptr<SnapshotRemap> remap;
 public:
  virtual bool open(const char *) = 0;
  virtual bool close() = 0;
  virtual bool write(const void *, size_t) = 0;
  bool is_snapshot = false, packed_id = true, numeric_array = false;
  bool use_buf = true;
  const void *packed_data = nullptr;
  size_t packed_size = 0;
  const Info *packed_owner = nullptr;
};
'''

EXERCISE = r'''
int main(int argc, char **argv) {
  Info info;
  const size_t block = 1 << 20;
  std::string image(block * 3 + 57, 'P'), mesh(block + 5, 'M');
  std::string expected = "head" + image + mesh + "end";
  {
    BlendSnapshot stream;
    stream.captured_ns = 1700000000123456000LL;
    stream.packed_owner = &info;
    stream.packed_data = image.data();
    stream.packed_size = image.size();
    assert(stream.write("head", 4));
    assert(stream.write(image.data(), image.size()));
    assert(stream.write(mesh.data(), mesh.size()));
    assert(stream.write("end", 3));
    assert(info.count == 2 && stream.pinned == image.size());
    assert(stream.copied == 7 + mesh.size());
    assert(stream.chunks[1].data == image.data());
    mesh.assign(mesh.size(), 'X');
    assert(BLO_snapshot_write(stream, argv[1], false, false));
    struct stat meta{};
    assert(stat(argv[1], &meta) == 0 && meta.st_mtime == 1700000000);
    assert(info.count == 1 && stream.charged == 0);
    assert(BlendSnapshot::resident.load() == 0 && !stream.slabs.back().data);
    assert(!BLO_snapshot_write(stream, argv[1], false, false)); // exclusive
  }
  assert(info.count == 1);
  {
    BlendSnapshot first, second;
    assert(first.charge(BlendSnapshot::overlap_limit - block));
    assert(second.charge(block));
    assert(!second.charge(1) && second.full);
    assert(!BlendSnapshot::room());
    first.refund(first.charged);
    assert(BlendSnapshot::room());
  }
  {
    BlendSnapshot geo;
    geo.packed_id = false;
    geo.numeric_array = true;
    geo.packed_owner = &info;
    geo.packed_data = mesh.data();
    geo.packed_size = mesh.size();
    assert(geo.write(mesh.data(), mesh.size()));
    assert(geo.pinned == mesh.size() && geo.copied == 0 && geo.slabs.empty());
    assert(geo.write(mesh.data(), mesh.size()-1));
    geo.numeric_array = false;
    assert(geo.write(mesh.data(), mesh.size()));
    assert(geo.copied == 2*mesh.size()-1);
  }
  assert(info.count == 1 && BlendSnapshot::resident.load() == 0);
  std::ifstream f(argv[1], std::ios::binary);
  std::string bytes((std::istreambuf_iterator<char>(f)), {});
  auto read = [&](size_t i) { uint32_t v; memcpy(&v, bytes.data() + i, 4); return v; };
  assert(read(bytes.size() - 4) == 0x8F92EAB1);
  assert(bytes[bytes.size() - 5] == 0);
  uint32_t n = read(bytes.size() - 9);
  size_t table = bytes.size() - 17 - n * 8;
  assert(read(table) == 0x184D2A5E && read(table + 4) == n * 8 + 9);
  std::string decoded;
  size_t offset = 0;
  for (uint32_t i = 0; i < n; ++i) {
    size_t size = read(table + 8 + i * 8), raw = read(table + 12 + i * 8);
    assert(raw <= block);
    std::string frame(raw, ' ');
    assert(ZSTD_decompress(frame.data(), raw, bytes.data() + offset, size) == raw);
    decoded += frame;
    offset += size;
  }
  assert(offset == table && decoded == expected);
  // An independent range partition must produce identical zstd bytes and TOC.
  BlendSnapshot split;
  split.remap = std::make_unique<SnapshotRemap>();
  for (size_t i=0; i<expected.size(); i+=123457) {
    BlendSnapshot part;
    part.scratch=true;
    part.remap = std::make_unique<SnapshotRemap>();
    assert(part.write(expected.data()+i, std::min(size_t(123457),expected.size()-i)));
    assert(split.adopt(part));
  }
  const std::string other = std::string(argv[1])+".split";
  assert(BLO_snapshot_write(split,other.c_str(),false,true));
  std::ifstream f2(other,std::ios::binary);
  assert(std::string(std::istreambuf_iterator<char>(f2),{})==bytes);
  BlendSnapshot cancelled;
  assert(cancelled.write("not-published",13));
  const std::string stage = other+".cancel";
  assert(!BLO_snapshot_write(cancelled,stage.c_str(),true,false));
  assert(access(stage.c_str(),F_OK)!=0);
}
'''


def test_standalone_sink_counts_and_roundtrip(tmp_path):
    compiler = shutil.which("c++")
    prefix = next((p for p in map(Path, ("/opt/homebrew", "/usr/local", "/usr"))
                   if (p / "include/zstd.h").exists()), None)
    if sys.platform == "win32" or not compiler or not prefix:
        pytest.skip("Requires POSIX C++ and libzstd headers")
    code = (BLO / "write_snapshot.hh").read_text()
    sink = (BLO / "snapshot_stream.hh").read_text()
    writer = code[code.index("static bool snapshot_compress"):code.index("}  // namespace blender")]
    unit = tmp_path / "sink.cc"
    profile = (BLO.parent / "BLO_save_profile.hh").read_text()
    unit.write_text(PRELUDE + "\nint BLI_system_thread_count() { return 4; }\n" + profile + "\nusing blender::BlendSaveProfile;\n" + sink
                    + (BLO / "snapshot_frames.hh").read_text() + writer + EXERCISE)
    binary = tmp_path / "exercise"
    subprocess.run([compiler, "-std=c++20", "-include", "pthread.h", "-include", "sys/resource.h",
                    str(unit), "-I" + str(prefix / "include"), "-L" + str(prefix / "lib"),
                    "-lzstd", "-o", str(binary)], check=True)
    subprocess.run([str(binary), str(tmp_path / "snapshot.part")], check=True)


def test_snapshot_pristine_owner_and_array_checks():
    writer = (BLO / "writefile.cc").read_text()
    reader = (BLO.parent / "BLO_read_write.hh").read_text()
    assert reader.index("owner = read_fn()") < reader.index("return BLO_snapshot_loaded_array(")
    assert "dynamic_cast<const ImplicitSharedValue<GArray<>> *>(owner)" in writer
    shared = writer.split("void BlendWriter::write_shared(")[1]
    for guard in ("!decoded", "decoded->version() != 0", "decoded->data.data != data",
                  "decoded->data.bytes != bytes", "bytes + sizeof(int) == wrap->face_bytes"):
        assert shared.index(guard) < shared.index("wrap->packed_owner = sharing_info")
    numeric = writer.split("static void write_numeric_array")[1].split("void BlendWriter::write_pointer_array")[0]
    assert "write_numeric_array(this->wd, checked_array_size(this->wd, num, sizeof(float[3])" in numeric
    assert writer.count("numeric_array = true") == 1


def test_local_snapshot_writer_visits_only_gather_and_write(tmp_path):
    """Run the actual pass dispatch with counting stand-ins for Blender's walkers."""
    compiler = shutil.which("c++")
    if sys.platform == "win32" or not compiler:
        pytest.skip("Requires POSIX C++")
    writer = (BLO / "writefile.cc").read_text()
    code = writer.split("static bool write_file_handle(")[1]
    dispatch = code[code.index("  const bool snapshot ="):code.index("  if (use_userdef)")]
    validate = writer.split("static void write_file_main_validate_pre(")[1].split(
        "static void write_file_main_validate_post(")[0]
    assert "!snapshot && !params.is_copypaste_buffer" in validate
    assert "!snapshot || bmain.libraries.first()" in validate
    assert "if (bmain.shapekeys.first() || (G.debug & G_DEBUG_IO))" in validate
    harness = r'''
#include <cassert>
#include <optional>
#include <cstdlib>
#include <vector>
template<class T> struct Vector : std::vector<T> {
  using std::vector<T>::vector;
  bool is_empty() const { return this->empty(); }
};
struct ID {};
struct Data {
  void *state = nullptr;
  bool pages = false;
  struct { Vector<int> id_session_uid_mapping; } mem;
  struct { Vector<int> used_ids; } stable_address_ids;
  bool native_recovery = false;
  bool is_snapshot = true, user_save = true, use_memfile = false, linked = false;
  struct { bool value; bool *first() { return value ? &value : nullptr; } } libraries;
};
int gather, address, reset, override_checks, write, libraries;
constexpr int n = 29339;
namespace write_ranges { constexpr size_t minimum_file = 1; }
#define USER_DEVELOPER_TOOL_TEST(...) false
#define BKE_main_id_refcount_recompute(...) assert(false)
#define write_blend_file_header(...)
#define write_renderinfo(...)
#define write_thumb(...)
#define write_global(...)
#define mywrite_flush(...)
#define BKE_main_id_indirect_linked_update(...) reset += n
#define ID_IS_OVERRIDE_LIBRARY_REAL(...) (++override_checks, false)
#define ID_IS_OVERRIDE_LIBRARY_VIRTUAL(...) false
#define BKE_lib_override_library_operations_create(...) assert(false)
#define write_id(...) write++
#define write_libraries(...) libraries += n
Vector<ID *> gather_local_ids_to_write(Data *d, bool, Data *, Data *disk, bool &, bool) {
  if (disk) address += n;
  gather += n;
  return Vector<ID *>(n, nullptr);
}
namespace disk_encode {
void local_ids(Data &, const Vector<ID *> &ids) { write += ids.size(); }
}
namespace undo_encode {
bool stock() { return false; }
bool probing = false;
struct TokenRanges { TokenRanges(Data &, bool) {} };
struct OrderedPins { OrderedPins(Data &, Data *, bool) { assert(false); } };
#define STREQ(a,b) false
bool BLI_thread_is_main() { return true; }
struct { int undomemory; } U;
struct { void *out; const Vector<ID *> *ids; } *live_probe = nullptr;
using disk_encode::local_ids;
}
using undo_encode::BLI_thread_is_main;
using undo_encode::U;
void run(Data *ww) {
  struct {
    void preserve_links(Data &) {}
    void prepare_override(Data &, ID &) {}
  } state;
  Data *wd = ww, *mainvar = ww;
  Data *current = nullptr, *compare = nullptr;
  struct { void mark(const char *){} } phases, timings;
''' + dispatch + r'''
}
int main() {
  Data d{};
  run(&d);
  assert(gather == n && write == n);
  assert(!address && !reset && !libraries && !override_checks);
  d.libraries.value = true;
  run(&d);
  assert(gather == 2*n && write == 2*n && reset == n && libraries == n);
  d.is_snapshot = false;
  d.libraries.value = false;
  run(&d);
  assert(address == n && reset == n && libraries == n && !override_checks);
}
'''
    unit = tmp_path / "walks.cc"
    unit.write_text(harness)
    binary = tmp_path / "walks"
    subprocess.run([compiler, "-std=c++20", str(unit), "-o", str(binary)], check=True)
    subprocess.run([str(binary)], check=True)


def test_user_save_exact_frames_and_short_footer(tmp_path):
    """Exercise real ZstdWriteWrap in reverse completion order with a counting allocator."""
    compiler = shutil.which("c++")
    prefix = next((p for p in map(Path, ("/opt/homebrew", "/usr/local", "/usr"))
                   if (p / "include/zstd.h").exists()), None)
    if sys.platform == "win32" or not compiler or not prefix:
        pytest.skip("Requires POSIX C++ and libzstd headers")
    writer = (BLO / "writefile.cc").read_text()
    impl = writer[writer.index("class ZstdWriteWrap :"):writer.index("static WriteData *writedata_new")]
    pre = PRELUDE.replace("  bool use_buf", """  const Info *frame_owner = nullptr;
  bool compressing = false;
  bool use_buf""")
    unit = tmp_path / "frames.cc"
    unit.write_text(pre + r'''
#include <functional>
#include <span>
#define BLI_assert assert
#define TASK_PRIORITY_HIGH 1
#define MEM_SAFE_DELETE_VOID(p) free(const_cast<void *>(p))
#define MEM_delete_void(p) free(const_cast<void *>(p))
struct Mixar_StallScope {Mixar_StallScope(const char *,const char *){}};
int allocations=0;
void *MEM_new_uninitialized(size_t n,const char *) {allocations++;return malloc(n);}
template<class T> using Array = std::vector<T>;
template<class T> struct Vector : std::vector<T> {
  void append(T item){this->push_back(std::move(item));}
  Vector &as_span(){return *this;}
  auto drop_front(size_t n){return std::span<T>(*this).subspan(n);}
};
struct TaskPool {void *user;std::vector<std::function<void()>> tasks;};
TaskPool *BLI_task_pool_create_background(void *user,int){return new TaskPool{user};}
void *BLI_task_pool_user_data(TaskPool *p){return p->user;}
void BLI_task_pool_push(TaskPool *p,void (*fn)(TaskPool *,void *),void *d,bool,void *){
  p->tasks.push_back([=]{fn(p,d);});
}
void BLI_task_pool_work_and_wait(TaskPool *p){
  while(!p->tasks.empty()){p->tasks.back()();p->tasks.pop_back();}
}
void BLI_task_pool_free(TaskPool *p){delete p;}
''' + impl + r'''
struct Output : WriteWrap {
  std::string data;
  int calls=0;
  bool full=false;
  bool open(const char *) override {return true;}
  bool close() override {return true;}
  bool write(const void *p,size_t n) override {
    if(++calls==3 && full)return false;
    data.append(static_cast<const char *>(p),n);
    return true;
  }
};
int main(){
  Info owner;
  const std::string src(1<<20,'p');
  std::string frame(ZSTD_compressBound(src.size()),0);
  frame.resize(ZSTD_compress(frame.data(),frame.size(),src.data(),src.size(),ZSTD_COMPRESSION_LEVEL));
  std::string expected=frame+frame;
  auto u32=[&](uint32_t n){expected.append(reinterpret_cast<char *>(&n),4);};
  u32(0x184D2A5E);u32(25);
  for(int i=0;i<2;i++){u32(frame.size());u32(src.size());}
  u32(2);expected.push_back(0);u32(0x8F92EAB1);
  for(bool full:{false,true}){
    Output out;
    out.full=full;
    ZstdWriteWrap wrap(out);
    assert(wrap.open("ignored"));
    allocations=0;
    wrap.frame_owner=&owner;
    assert(wrap.write(src.data(),src.size()));
    assert(owner.count==2 && allocations==0);
    wrap.frame_owner=nullptr;
    auto transient=src;
    assert(wrap.write(transient.data(),transient.size()));
    assert(allocations==1);
    transient[0]='q';
    assert(wrap.close()==!full);
    assert(owner.count==1 && out.calls==3);
    if(!full)assert(out.data==expected);
  }
}
''')
    binary = tmp_path / "frames"
    subprocess.run([compiler, "-std=c++20", str(unit), "-I" + str(prefix / "include"),
                    "-L" + str(prefix / "lib"), "-lzstd", "-o", str(binary)], check=True)
    subprocess.run([str(binary)], check=True)
