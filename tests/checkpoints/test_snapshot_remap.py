# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Run the actual deferred relocator with a small, adversarial DNA layout."""

from pathlib import Path
import shutil
import subprocess
import sys

import pytest

NATIVE = Path(__file__).parents[2] / "src/source/blender"
BLO = NATIVE / "blenloader/intern"

PRELUDE = r"""
#include <atomic>
#include <cassert>
#include <cstdint>
#include <cstring>
#include <memory>
#include <unordered_map>
#include <vector>
#include <algorithm>
#include <cstddef>
using uint = unsigned;
template<class K, class V> struct Map : std::unordered_map<K, V> {
  void add(K k, V v) { this->emplace(k,v); }
  template<class F> V lookup_or_add_cb(K k, F f) {
    auto it = this->find(k);
    if (it != this->end()) return it->second;
    return (*this)[k] = f();
  }
};
struct Object { uint64_t data[4]; };
struct LargeBHead8 { int code, SDNAnr; uint64_t old; int64_t len, nr; };
using BHead = LargeBHead8;
constexpr int ID_OB = 12;
struct MemFileChunk { size_t size; const char *buf; uint id_session_uid; };
struct MemFile { std::vector<MemFileChunk> chunks; };
namespace dna {
template<class T> int sdna_struct_id_get() {return 1;}
namespace pointers {
struct Ptr { int64_t offset; };
struct Ptrs : std::vector<Ptr> { bool is_empty() const { return empty(); } };
struct PointersInDNA {
  Ptrs pointers;
  int size_in_bytes = 32;
  auto &get_for_struct(int index) const { assert(index==1); return *this; }
};
}}
struct Stream {
  static constexpr size_t frame_size = 37;
  struct Slab { std::unique_ptr<char[]> data = std::make_unique<char[]>(frame_size); };
  std::vector<Slab> slabs;
  void put(const std::vector<char> &bytes) {
    slabs.resize((bytes.size()+frame_size-1)/frame_size);
    for (size_t i=0; i<bytes.size(); ++i) slabs[i/frame_size].data[i%frame_size] = bytes[i];
  }
  std::vector<char> read(size_t size) {
    std::vector<char> out(size);
    for (size_t i=0; i<size; ++i) out[i] = slabs[i/frame_size].data[i%frame_size];
    return out;
  }
};
"""

EXERCISE = r"""
int main() {
  auto layouts=std::make_shared<dna::pointers::PointersInDNA>();
  layouts->pointers.push_back({0});
  layouts->pointers.push_back({24});
  SnapshotRemap plan;
  plan.layouts=layouts;
  constexpr uint64_t base=0xBEEF0000ULL;
  constexpr int n=30000;
  std::vector<char> bytes(26, 'h'), expected=bytes;
  auto block=[&](auto raw, auto disk) {
    auto append=[](auto &buf, const auto &v) {
      size_t off=buf.size(); buf.resize(off+sizeof(v)); memcpy(buf.data()+off,&v,sizeof(v));
    };
    append(bytes,raw); append(expected,disk);
  };
  // The first header token straddles slabs. Both pointers point forwards.
  for(int i=0; i<n; i++) {
    plan.headers.push_back(bytes.size());
    block(BHead{ID_OB,1,base+i,32,1}, BHead{ID_OB,1,uint64_t(i+1)*16,32,1});
    block(Object{base+(i+1)%n,base,0,0}, Object{uint64_t((i+1)%n+1)*16,base,0,0});
  }
  // An omitted packed payload occupies no slab space.
  plan.headers.push_back(bytes.size());
  block(BHead{3,0,base,5000000,1},BHead{3,0,16,5000000,1});
  plan.headers.push_back(bytes.size()|SnapshotRemap::array_bit);
  block(BHead{3,0,base,24,1},BHead{3,0,16,24,1});
  block(base+1,32ULL); block(0ULL,0ULL); block(base,16ULL);
  plan.headers.push_back(bytes.size());
  block(BHead{},BHead{});
  Stream s; s.put(bytes);
  plan.copied=bytes.size();
  assert(s.read(bytes.size())!=expected);
  assert(plan.apply(s));
  assert(s.read(bytes.size())==expected);
  plan.headers={bytes.size()-1};
  assert(!plan.apply(s));
}
"""


def test_relocate_all_and_only_pointer_fields(tmp_path):
    compiler = shutil.which("c++")
    if sys.platform == "win32" or not compiler:
        pytest.skip("requires standalone c++")
    unit = tmp_path / "remap.cc"
    unit.write_text(PRELUDE + '\n#include "snapshot_remap.hh"\n' + EXERCISE)
    binary = tmp_path / "remap"
    subprocess.run([compiler, "-std=c++20", str(unit), "-I", str(BLO), "-o", str(binary)], check=True)
    subprocess.run([str(binary)], check=True)


def test_raw_screen_inventory_reads_compatibility_blocks(tmp_path):
    import runpy
    import struct
    check = runpy.run_path(str(Path(__file__).parents[1] / "qa/stock_snapshot_check.py"))
    path = tmp_path / "sample.mixar"
    header = struct.Struct("<4siQqq")
    with path.open("wb") as f:
        f.write(b"BLENDER17-01v0503")
        for name in (b"Layout", b"Bubble"):
            f.write(header.pack(b"SN", 1, 100, 298, 1))
            f.write(bytes(40) + (b"SR" + name).ljust(258, b"\0"))
        f.write(header.pack(b"ENDB", 0, 0, 0, 0))
    assert check["screen_names"](path) == ["Bubble", "Layout"]
