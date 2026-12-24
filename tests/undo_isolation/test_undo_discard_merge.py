# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise the production memfile splice without building Blender."""

from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[2]
B = ROOT / "src/source/blender"
helpers = runpy.run_path(str(ROOT / "tests/test_outliner_delta.py"))
native = helpers["run_cpp"]


STUBS = r"""
#include <cassert>
#include <cstddef>
#include <unordered_map>
#include <unordered_set>
#include <vector>
#define BLI_assert assert
using std::size_t;
template<class K, class V> struct Map : std::unordered_map<K,V> {
  void add(K k,V v){this->emplace(k,v);}
  bool is_empty(){return this->empty();}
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
"""


def test_discard_aligned_and_reordered(tmp_path):
    merge = (B / "blenloader/intern/undofile.cc").read_text()
    history = (B / "editors/undo/memfile_undo_history.hh").read_text()
    native(tmp_path, STUBS + helpers["function"](merge, "void BLO_memfile_merge(") + "\n" +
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


def test_equal_buffers_within_one_step(tmp_path):
    """Trim and discard histories whose steps hold one buffer several times."""
    merge = (B / "blenloader/intern/undofile.cc").read_text()
    native(tmp_path, STUBS + helpers["function"](merge, "void BLO_memfile_merge(") + r"""
#include <cstdlib>
#include <list>
#include <map>
#include <utility>
using Doc = std::vector<std::pair<int, std::vector<int>>>;
static char pool[4096];
static std::map<const char *, int> content;
static size_t used;

/* The writer compares with the reference chunk by chunk and seeks at each ID. */
static MemFile write(const MemFile *ref, const Doc &ref_doc, const Doc &doc) {
  std::map<int, size_t> start;
  size_t at = 0, cursor = 0;
  for (auto &id : ref_doc) { start[id.first] = at; at += id.second.size(); }
  MemFile out;
  for (auto &id : doc) {
    if (ref && start.count(id.first)) cursor = start[id.first];
    for (int value : id.second) {
      const char *buf = nullptr;
      if (ref && cursor < ref->chunks.size()) {
        const char *old = ref->chunks[cursor++].buf;
        if (content.at(old) == value) buf = old;
      }
      const bool borrowed = buf;
      if (!buf) { buf = &pool[used++]; content[buf] = value; }
      out.chunks.push_back({buf, borrowed});
      out.size += borrowed ? 0 : 7;
    }
  }
  return out;
}

static void check(std::list<MemFile> &steps) {
  std::map<const char *, int> owners;
  for (auto &step : steps) {
    size_t bytes = 0;
    for (auto &c : step.chunks) {
      assert(!freed.contains(c.buf));
      owners[c.buf] += !c.is_identical;
      bytes += c.is_identical ? 0 : 7;
    }
    assert(bytes == step.size);
  }
  for (auto &owner : owners) assert(owner.second == 1);
}

int main() {
  char data[2] = {};
  MemFile first{{{data, false}, {data, true}}, 7};
  MemFile second{{{data + 1, false}, {data, true}}, 7};
  BLO_memfile_merge(&first, &second);
  assert(freed.empty() && !second.chunks[1].is_identical && second.size == 14);

  for (int seed = 0; seed < 20000; ++seed) {
    std::srand(seed);
    freed.clear(); content.clear(); used = 0;
    int unique = 100, next_id = 1;
    Doc doc;
    for (int i = 2 + rand() % 3; i; --i) doc.push_back({next_id++, {unique++}});
    std::list<MemFile> steps;
    std::list<Doc> docs;
    for (int push = 0; push < 12; ++push) {
      for (int edits = 1 + rand() % 2; edits; --edits) {
        auto &id = doc[rand() % doc.size()].second;
        const int kind = rand() % 8;
        if (kind < 3 && id.size() == 1) id.insert(id.end(), 2 + rand() % 3, 7);
        else if (kind < 5 && id.size() > 1) id[1 + rand() % (id.size() - 1)] = unique++;
        else if (kind == 6) doc.insert(doc.begin() + rand() % doc.size(), {next_id++, {unique++}});
        else if (kind == 7 && doc.size() > 2) doc.erase(doc.begin() + rand() % doc.size());
        else id[0] = unique++;
      }
      steps.push_back(write(steps.empty() ? nullptr : &steps.back(),
                            docs.empty() ? Doc{} : docs.back(), doc));
      docs.push_back(doc);
      while (steps.size() > 4) {
        /* The step limit drops the oldest, a new branch drops one in the middle. */
        const int at = rand() % 3 ? 0 : 1 + rand() % 2;
        auto victim = std::next(steps.begin(), at);
        BLO_memfile_merge(&*victim, &*std::next(victim));
        steps.erase(victim);
        docs.erase(std::next(docs.begin(), at));
      }
      check(steps);
    }
  }
}
""")


def test_discard_run_splices_once_per_survivor(tmp_path):
    merge = (B / "blenloader/intern/undofile.cc").read_text()
    history = (B / "editors/undo/memfile_undo_history.hh").read_text()
    stubs = STUBS.replace("using std::size_t;", "using std::size_t; int maps,sets;")
    stubs = stubs.replace("  void add(K k,V v)", "  Map(){++maps;} void add(K k,V v)")
    stubs = stubs.replace("  void add(K k)", "  Set(){++sets;} void add(K k)")
    native(tmp_path, stubs + helpers["function"](merge, "void BLO_memfile_merge(") + r"""
struct UndoStep {
  UndoStep *prev=nullptr,*next=nullptr;
  bool mixar_abandoned=false;
  size_t data_size=0;
};
struct MemFileUndoData {MemFile memfile; size_t undo_size=0;};
struct MemFileUndoStep {UndoStep step; MemFileUndoData *data; bool spliced=false;};
UndoStep *BKE_undosys_step_same_type_prev(UndoStep *p){return p->prev;}
UndoStep *BKE_undosys_step_same_type_next(UndoStep *p){return p->next;}
void BKE_memfile_undo_free(MemFileUndoData *d){BLO_memfile_free(&d->memfile);}
int clears;
void BLO_memfile_clear_future(MemFile *f){
  ++clears;
  for(auto &c:f->chunks)c.is_identical_future=false;
}
""" + history[history.index("static void memfile_future_flags_recompute("):] + r"""
int main(){
  char buf[7];
  auto a=buf,b=a+1,c=b+1,d=c+1,e=d+1,f=e+1,g=f+1;
  for(bool tail : {false,true}){
    freed.clear();
    MemFileUndoStep steps[7]{};
    MemFileUndoData files[7]{};
    auto init=[&](int i,Chunks chunks,bool dead=false){
      auto &step=steps[i];
      step.data=&files[i];
      step.data->memfile.chunks=chunks;
      step.step.mixar_abandoned=dead;
      if(i){
        step.step.prev=&steps[i-1].step;
        steps[i-1].step.next=&step.step;
      }
    };
    init(0,{{a,false},{b,false}});
    init(1,{{a,true},{c,false},{c,true},{b,true}},true);
    init(2,{{d,false},{c,true},{a,true},{c,true}},true);
    init(3,{{c,true},{a,true},{c,true}});
    init(4,{{e,false},{c,true},{a,true}},true);
    init(5,{{f,false},{e,true},{a,true},{c,true}},true);
    if(!tail)init(6,{{g,false},{e,true},{c,true},{e,true}});
    maps=sets=clears=0;
    for(int i : {5,4,2,1}){
      auto *p=&steps[i].step;
      memfile_undosys_step_free(p);
      p->prev->next=p->next;
      if(p->next)p->next->prev=p->prev;
    }
    assert(maps==2 && sets==0 && clears==int(tail));
    auto &base=files[0].memfile.chunks;
    assert(base[0].is_identical_future && !base[1].is_identical_future);
    auto &mid=files[3].memfile.chunks;
    assert(mid[0].is_identical!=mid[2].is_identical && mid[1].is_identical);
    assert(mid[0].is_identical_future==!tail && mid[2].is_identical_future==!tail);
    assert(!mid[1].is_identical_future);
    for(int i:{3,6}){
      if(tail && i==6)break;
      assert(steps[i].step.data_size==7 && files[i].undo_size==7 && files[i].memfile.size==7);
    }
    assert(freed.size()==2+int(tail) && freed.contains(d) && freed.contains(f));
    if(!tail){
      auto &last=files[6].memfile.chunks;
      assert(last[1].is_identical!=last[3].is_identical && last[2].is_identical);
      BLO_memfile_free(&files[6].memfile);
    }
    BLO_memfile_free(&files[3].memfile);
    BLO_memfile_free(&files[0].memfile);
    assert(freed.size()==7-int(tail));
  }
}
""")
