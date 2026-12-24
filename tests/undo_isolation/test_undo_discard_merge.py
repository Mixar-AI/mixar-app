# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise the production memfile splice without building Blender."""

from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[2]
B = ROOT / "src/source/blender"
helpers = runpy.run_path(str(ROOT / "tests/test_outliner_delta.py"))
native = helpers["run_cpp"]


def test_discard_aligned_and_reordered(tmp_path):
    merge = (B / "blenloader/intern/undofile.cc").read_text()
    history = (B / "editors/undo/memfile_undo_history.hh").read_text()
    native(tmp_path, r"""
#include <cassert>
#include <cstddef>
#include <unordered_map>
#include <unordered_set>
#include <vector>
#define BLI_assert assert
using std::size_t;
template<class K, class V> struct Map : std::unordered_map<K,V> {
  void add(K k,V v){this->emplace(k,v);}
  V lookup_default(K k,V v){return this->count(k) ? this->at(k) : v;}
};
template<class K> struct Set : std::unordered_set<K> {
  void add(K k){this->insert(k);}
  bool contains(K k){return this->count(k);}
};
struct MemFileChunk {
  const char *buf;
  bool is_identical;
  size_t size=7;
  bool is_identical_future=true;
  MemFileChunk *next=nullptr;
};
struct Chunks : std::vector<MemFileChunk> {
  using std::vector<MemFileChunk>::vector;
  MemFileChunk *first() {
    for(size_t i=1;i<size();i++) (*this)[i-1].next=&(*this)[i];
    return empty()? nullptr : data();
  }
};
struct MemFile {Chunks chunks;size_t size=0;};
Set<const char *> freed;
void BLO_memfile_free(MemFile *f){
  for(auto &c:f->chunks) if(!c.is_identical) assert(freed.insert(c.buf).second);
  f->chunks.clear();
}
""" + helpers["function"](merge, "void BLO_memfile_merge(") + "\n" +
        helpers["function"](history, "static void memfile_future_flags_recompute(") + r"""
int main(){
  char data[5] = {};
  for(bool reorder: {false,true}) {
    freed.clear();
    auto a=data, b=a+1, c=b+1, d=c+1, e=d+1;
    MemFile base{{{a,false},{b,false},{c,false}}};
    MemFile dead{{{d,false},{b,true},{c,true},{e,false}}};
    MemFile tail{{{d,true},{b,true},{c,true},{e,true}}};
    MemFile live{{{d,true},{b,true},{c,true}}};
    if(reorder) std::swap(live.chunks[1],live.chunks[2]);
    // Newest first. Drop e, inherit d only at the second merge.
    BLO_memfile_merge(&tail,&live);
    memfile_future_flags_recompute(&dead,&live);
    assert(live.size==0 && freed.empty());
    assert(dead.chunks[0].is_identical_future && !dead.chunks[3].is_identical_future);
    BLO_memfile_merge(&dead,&live);
    memfile_future_flags_recompute(&base,&live);
    assert(live.size==7 && freed.size()==1 && freed.contains(e));
    assert(!base.chunks[0].is_identical_future && base.chunks[1].is_identical_future);
    assert(base.chunks[2].is_identical_future && !live.chunks[0].is_identical);
    assert(live.chunks[1].is_identical && live.chunks[2].is_identical);
    BLO_memfile_merge(&base,&live);
    assert(live.size==21 && freed.size()==2 && freed.contains(a));
    BLO_memfile_free(&live);
    assert(freed.size()==5);
  }
}
""")
