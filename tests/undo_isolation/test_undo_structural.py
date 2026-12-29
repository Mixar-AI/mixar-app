# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Exercise the overlay with the existing native stand-ins and optional real app."""

import os
from pathlib import Path
import runpy
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/undo_isolation"
BLENDER = ROOT / "src/source/blender"
PROBE = runpy.run_path(str(ROOT / "tests/qa/undo_structural_probe.py"))


@pytest.mark.parametrize("fixture", ["single", "shared", "animated", "heavy", "dependencies"])
def test_churn(tmp_path, monkeypatch, fixture):
    if not os.getenv("MIXAR_APP"):
        pytest.skip("requires MIXAR_APP")
    binary = runpy.run_path(str(FIXTURES / "test_undo_isolation.py"))["BINARY"]
    assert binary
    for key in ("MIXAR_USER_RESOURCES", "BLENDER_USER_RESOURCES"):
        monkeypatch.setenv(key, str(tmp_path))
    PROBE["launch"](binary, fixture=fixture, verify=True, trace=tmp_path / "trace.log")


def native(tmp_path, text):
    fixture = tmp_path / "structural.cc"
    fixture.write_text(text)
    out = tmp_path / "structural"
    compiler = shutil.which("c++") or shutil.which("clang++") or shutil.which("g++")
    if not compiler:
        pytest.skip("C++ compiler unavailable")
    subprocess.run([compiler, "-std=c++20", "-Wall", "-Wsign-compare", "-Werror", "-I", FIXTURES,
                    "-I", BLENDER / "blenkernel/intern", "-I", BLENDER / "blenloader",
                    "-I", BLENDER / "depsgraph/intern/builder", fixture, "-o", out], check=True)
    subprocess.run([out], check=True)


def test_indexed_shared_survivors(tmp_path):
    native(tmp_path, r"""
#include "undo_work_stubs.hh"
using namespace blender;
int main()
{
  ID a{1}, b{2}, c{3};
  UndoOwnerMap owners;
  owners.owner = UINT32_MAX;
  owners.shared = 2;
  uint64_t tokens[] = {0, uint64_t(&a), 0, uint64_t(&b), 0, uint64_t(&c)};
  auto key = [&](int i) { return reinterpret_cast<char *>(&tokens[i * 2]); };
  Chunk live[] = {{live + 1, 1, key(0)}, {live + 2, 2, key(1)}, {nullptr, 3, key(2)}};
  Chunk saved[] = {{saved + 1, 1, key(0)}, {nullptr, 3, key(2)}};
  MemFile probe{{live}}, target{{saved}};
  for (bool rebound : {false, true}) {
    saved[1].buf = key(rebound ? 1 : 2);
    UndoTabReuse reuse;
    reuse.multi = true;
    reuse.dictionary = &probe;
    reuse.to = &target;
    reuse.live_map = reuse.source_map = &owners;
    reuse.walk.entries = {{1, &a}, {2, &b}, {3, &c}};
    reuse.shared_restore.add(1);
    reuse.shared_restore.add(2);
    reuse.compare_live(probe, 7);
    assert(reuse.ready && !reuse.aligned && reuse.membership);
    assert(reuse.membership->rebound == rebound);
    assert(!reuse.can_reuse(a, &owners, 7));
    assert(reuse.try_reuse(a, &owners, 7, false, true));
    assert(!reuse.can_reuse(b, &owners, 7, true, true));
    assert(!reuse.can_reuse(c, &owners, 7, true, true));
  }
}
""")


def test_layer_relocation(tmp_path):
    source = (FIXTURES / "graph_patch_work.cc").read_text()
    marker = "  Snapshot unchanged = next;"
    assert source.count(marker) == 1
    native(tmp_path, source.replace(marker, """
  {
    Snapshot moved = next;
    moved.layer++;
    rejection(old, moved, "layer");
    Plan p;
    assert(!difference(old, moved, p, true));
    assert(p.added.empty() && p.removed.empty());
    moved.rows.back().shape.uid++;
    Plan wrong;
    assert(!strcmp(difference(old, moved, wrong, true), "identity"));
  }
""" + marker))


def test_surviving_bases(tmp_path):
    # Use the production sparse flush oracle with an extra dangling old copy
    # and a missing middle base. No stale pointer can be read to match either.
    for path in FIXTURES.glob("sparse*"):
        if path.suffix in {".hh", ".cc", ".inc"}:
            shutil.copyfile(path, tmp_path / path.name)
    stubs = tmp_path / "sparse_eval_stubs.hh"
    stubs.write_text(stubs.read_text().replace(
        "inline bool BKE_animdata_id_is_animated(const ID *) { return true; }",
        "inline bool BKE_animdata_id_is_animated(const ID *id) { return id->name != 812; }"))
    header = tmp_path / "sparse_reader_test.hh"
    text = header.read_text()
    marker = "    g.view_layer->layer_collections.head = copy.view_layers.first()"
    assert text.count(marker) == 1
    header.write_text(text.replace(marker, """
    std::swap(evaluated[3].object, evaluated[4].object);
    layer.patch = layer.reader = true;
    layer.bound = false;
    update(ID_RECALC_HIERARCHY | ID_RECALC_BASE_FLAGS);
    assert(layer.filtered && x.trace.size() == 2);
    g.has_animated_visibility = true;
    for (auto &base : bases) {
      base.object->id.name = 812;
    }
    evaluated[4].flag_legacy ^= 1;
    layer.reader = true;
    layer.bound = false;
    update(ID_RECALC_HIERARCHY | ID_RECALC_BASE_FLAGS);
    assert(layer.filtered && x.trace.size() == 2);
    g.has_animated_visibility = false;
    for (auto &base : bases) {
      base.object->id.name = 3;
    }
    for (bool removal : {true, false}) {
      if (removal) {
        blender::Base retired;
        retired.object = reinterpret_cast<Object *>(uintptr_t(1));
        evaluated.insert(evaluated.begin() + 8, retired);
      }
      else {
        evaluated.erase(evaluated.begin() + 8);
      }
      for (int64_t i = 0; i < evaluated.size(); ++i) {
        evaluated[i].next = i + 1 < evaluated.size() ? &evaluated[i + 1] : nullptr;
        evaluated[i].base_orig = reinterpret_cast<blender::Base *>(uintptr_t(1));
      }
      layer.reader = true;
      layer.bound = false;
      update(ID_RECALC_HIERARCHY | ID_RECALC_BASE_FLAGS);
      assert(layer.filtered && !g.time.work.full);
      assert(x.trace.size() == (removal ? 2u : 7u));
      assert(evaluated[8].base_orig == &bases[8]);
    }
""" + marker))
    run = runpy.run_path(str(FIXTURES / "test_sparse_eval.py"))["native"]
    run.__globals__["HERE"] = tmp_path
    run(tmp_path)


def test_removed_payload(tmp_path):
    native(tmp_path, r"""
#include <cassert>
#include <cstdint>
#include <cstdlib>
#include <cstdio>
#include <unordered_map>
#include <vector>
#include <cstring>
struct BHead { int code; int nr; int64_t len; };
struct Mesh { int field; };
struct Object { int field; };
enum { ID_OB, ID_ME, ID_OTHER };
#define ELEM(v, a, b) ((v) == (a) || (v) == (b))
struct ID {
  uint32_t session_uid;
  int type;
  bool lib = false;
  int id_type() const { return type; }
};
struct MemFileChunk {
  uint32_t id_session_uid;
  void *next = nullptr;
};
struct MemFile {
  struct List : std::vector<MemFileChunk> {
    MemFileChunk *last() { return empty() ? nullptr : &back(); }
  } chunks;
  bool pages = false;
};
struct WriteData {
  struct {
    MemFile *reference_memfile;
    MemFile *written_memfile;
    uint32_t current_id_session_uid;
    MemFileChunk *reference_current_chunk;
    std::unordered_map<uint32_t, MemFileChunk *> id_session_uid_mapping;
  } mem;
  struct Buffer { size_t used_len; const void *buf; } buffer{};
};
namespace undo_encode {
struct Probe {
  MemFile *out;
  uint32_t absent_uid = 0;
  size_t skipped_owners = 0;
  bool owners_indexed = false;
  struct Owners : std::unordered_map<uint32_t, bool> {
    void add(uint32_t uid, bool value) { emplace(uid, value); }
  } audit_owners{};
};
Probe *live_probe;
bool checking = false;
}
#include "intern/write_undo_removed.hh"
using namespace undo_encode;
int main()
{
  MemFile file{}, target{};
  Probe probe{&file};
  live_probe = &probe;
  MemFileChunk next{2}, first{1, &next};
  WriteData wd{{&target, &file, 3, &first, {{1, &first}, {2, &next}}}};
  ID gone{3, ID_ME};
  note_probe_owner(wd, gone);
  assert(owner_only(wd) && probe.skipped_owners == 1);
  assert(wd.mem.reference_current_chunk == &first);
  wd.mem.current_id_session_uid = 4;
  assert(!owner_only(wd));
  note_probe_owner(wd, ID{4, ID_OB});
  assert(owner_only(wd) && probe.skipped_owners == 2);
  wd.mem.written_memfile = &target;
  assert(!owner_only(wd));
  wd.mem.written_memfile = &file;
  for (ID keep : {ID{2, ID_ME}, ID{3, ID_OTHER}, ID{3, ID_OB, true}}) {
    wd.mem.current_id_session_uid = keep.session_uid;
    file.chunks.push_back({keep.session_uid});
    note_probe_owner(wd, keep);
    assert(!owner_only(wd));
  }
  target.pages = true;
  wd.mem.current_id_session_uid = 3;
  note_probe_owner(wd, gone);
  assert(!owner_only(wd));
  target.pages = false;
  checking = true;
  target.chunks.push_back({1});
  note_probe_owner(wd, gone);
  note_probe_owner(wd, ID{4, ID_OB});
  assert(!owner_only(wd) && probe.skipped_owners == 2);
  assert(probe.owners_indexed && probe.audit_owners.size() == 1);
}
""")


def test_multiple_layer_bindings(tmp_path):
    native(tmp_path, r"""
#include <cassert>
#include <cstring>
#include <utility>
#define STREQ(x,y) (std::strcmp(x,y)==0)
struct Layer { Layer *next, *prev; const char *name; int data; };
struct Layers {
  Layer *head, *tail;
  bool is_single() const { return head && head == tail; }
  Layer *first() const { return head; }
};
#include "intern/readfile_undo_layers.hh"
int main()
{
  Layer a{nullptr, nullptr, "Main", 1}, b{nullptr, &a, "Other", 2};
  Layer c{nullptr, nullptr, "Main", 3}, d{nullptr, &c, "Renamed", 4};
  a.next = &b;
  Layers old{&a, &b}, incoming{&c, &c};
  assert(!matching_layers(old, incoming));
  c.next = &d;
  incoming.tail = &d;
  assert(!matching_layers(old, incoming));
  d.name = "Other";
  assert(matching_layers(old, incoming));
  restore_layers(incoming, old);
  assert(incoming.first() == &a && incoming.tail == &b);
  assert(a.next == &b && b.prev == &a && a.data == 3 && b.data == 4);
  assert(old.first() == &c && old.tail == &d);
  assert(c.next == &d && d.prev == &c && c.data == 1 && d.data == 2);
}
""")


def test_pinned_mesh_extent(tmp_path):
    proof = (BLENDER / "blenloader/intern/write_undo_pinned.hh").read_text()
    block = proof[proof.index("static bool pinned_block"):proof.index("/* Only a synchronous")]
    native(tmp_path, r"""
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <cstring>
#include "intern/undo_pinned_data.hh"
struct Storage {
  struct Sizes { size_t lookup_default(uint64_t, size_t) const { return 6; } } size_by_address_id;
  struct Pins {
    const void *data, *sharing_info;
    const Pins *lookup_ptr(uint64_t) const { return this; }
  } sharing_info_by_address_id;
};
struct Chunk { const char *buf; int id_session_uid; size_t size; Chunk *next; };
using namespace blender::undo_pinned;
using MemFileChunk = Chunk;
constexpr int ID_ME = 2, BLO_CODE_DATA = 3;
struct Mesh { uint64_t field; };
struct BHead { int code, SDNAnr; const void *old; int64_t len, nr; };
""" + block + r"""
int main()
{
  const char data[] = "abcdef";
  Storage s{{}, {data, data}};
  assert(matches(&s, uint64_t(data), 6));
  assert(!matches(&s, uint64_t(data), 5));
  assert(!matches(&s, uint64_t(data+1), 6));
  s.sharing_info_by_address_id.sharing_info = nullptr;
  assert(!matches(&s, uint64_t(data), 6));
  Chunk tail{"ef", 9, 2, nullptr}, first{"abcd", 9, 4, &tail};
  struct Header { BHead owner; Mesh me; BHead array; } header{
      {ID_ME, 5, &header, sizeof(Mesh), 1}, {}, {BLO_CODE_DATA, 0, data, 6, 1}};
  Chunk owner{reinterpret_cast<const char *>(&header), 9, sizeof(header), &first};
  assert(pinned_block(&owner, &first, data, 6));
  Chunk next{reinterpret_cast<const char *>(&header.array), 9, sizeof(BHead), &first};
  assert(pinned_block(&owner, &first, data, 6, &next));
  assert(!pinned_block(&owner, &first, data + 1, 6, &next));
  assert(!pinned_block(&owner, &first, data + 1, 6));
  assert(!pinned_block(&owner, &first, data, 5));
  header.array.SDNAnr = 7;
  assert(!pinned_block(&owner, &first, data, 6));
  header.array.SDNAnr = 0;
  header.owner.len++;
  assert(!pinned_block(&owner, &first, data, 6));
  assert(covers(&first, 6, 4, data));
  assert(!covers(&first, 6, 4, "abcdeg"));
  assert(!covers(&first, 6, 3, nullptr));
  assert(!covers(&first, 5, 0, data));
  assert(!covers(&first, 7, 0, nullptr));
  tail.id_session_uid = 10;
  assert(!covers(&first, 6, 0, data));
}
""")


def test_retained_directional_sync(tmp_path):
    source = (BLENDER / "blenkernel/intern/undo_tabs_selection.hh").read_text()
    tail = source[source.index("static bool same_tail"):source.index("/* BKE_base_eval_flags")]
    native(tmp_path, r"""
#include "undo_work_stubs.hh"
namespace blender {
constexpr int ID_RECALC_PARAMETERS = 32, ID_NT = 9, ID_KE = 11, ID_CU_LEGACY = 101;
constexpr int OB_MODE_OBJECT = 0, ID_RECALC_SYNC_TO_EVAL = 8, ID_RECALC_BASE_FLAGS = 16;
template<class T> T id_cast(const ID &id) { return reinterpret_cast<T>(id); }
struct { UndoTabReuse reuse; } g_partial;
namespace undo_tabs {
using Cursor = RunIndex<MemFileChunk>;
""" + tail + r"""
}
#include "undo_tabs_retained.hh"
}
using namespace blender;
int main()
{
  Object ob{};
  ob.id.session_uid = 1;
  struct Header { int code, sdna; const void *old; int64_t len, nr; };
  struct Run { Header head; Object body; } a{{ID_OB, 1, &ob, sizeof(ob), 1}, ob}, b = a;
  a.body.id.recalc_up_to_undo_push = 8;
  Chunk live{nullptr, 1, reinterpret_cast<char *>(&a), sizeof(a)};
  Chunk saved{nullptr, 1, reinterpret_cast<char *>(&b), sizeof(b)};
  auto &r = g_partial.reuse;
  r.ready = r.adjacent = true;
  r.membership = std::make_unique<UndoTabReuse::Membership>();
  assert(r.membership->a.build(&live) && r.membership->b.build(&saved));
  auto test = [&](int flags=8) { return BKE_undo_tabs_retained_recalc(ob.id, flags); };
  assert(test() == 0 && test(24) == 0 && r.retained_sync == 2);
  assert(test(9) == 9);
  b.body.visibility_flag = 1;
  assert(test() == 8);
  b.body.visibility_flag = 0;
  b.body.id.recalc = 8;
  assert(test() == 8);
  b.body.id.recalc_up_to_undo_push = 8;
  assert(test() == 0 && r.retained_sync == 3);
  assert(test(40) == 0 && test(32) == 32 && test(41) == 41 && r.replay.pairs == 2);
  b.body.id.recalc_up_to_undo_push = 0;
  b.body.id.recalc = 0;
  ob.id.recalc_after_undo_push = 8;
  assert(test() == 8);
  ob.id.recalc_after_undo_push = 0;
  Chunk extra{nullptr, 1, "x", 1};
  saved.next = &extra;
  assert(test() == 8);
  saved.next = nullptr;
  r.history_identical.add(1);
  ob.id.recalc = 2;
  assert(test(7) == 2 && r.identical_replays == 1);
  ob.pose = true;
  assert(test(7) == 7);
  ob.pose = false;
  ob.id.recalc_after_undo_push = 4;
  assert(test(7) == 7);
  ob.id.recalc_after_undo_push = ob.id.recalc = 0;
  r.adjacent = false;
  assert(test() == 8);
  r.adjacent = r.aligned = true;
  r.membership.reset();
  r.changed.add(1, UndoTabReuse::Runs{&live, &saved});
  assert(test() == 0 && test(40) == 0 && test(32) == 32);
  b.body.visibility_flag = OB_HIDE_VIEWPORT;
  assert(test(40) == 40);
  b.body.visibility_flag = 0;
  r.mode_blocked = true;
  assert(test() == 8);
}
""")


def test_owner_link_replay(tmp_path):
    source = (FIXTURES / "undo_topology_work.cc").read_text().split('#include "undo_tabs_users.hh"')[0]
    native(tmp_path, source + r"""
using namespace blender;
int main()
{
  Scene scene;
  scene.id = {1, ID_SCE};
  Object ob;
  ob.id.session_uid = 2;
  scene.id.edge = &ob.id;
  ob.adt = true;
  ob.id.edge = &scene.id;
  ob.id.cb_flag = IDWALK_CB_LOOPBACK;
  Main main;
  main.ids.append(&scene.id);
  main.ids.append(&ob.id);
  UndoTopology topology;
  UndoOwnerEdges edges;
  assert(!topology.match(&main, nullptr, nullptr, nullptr, nullptr, &edges));
  int visits = 0;
  auto visit = [&](ID *id) { assert(id == &ob.id); ++visits; };
  assert(edges.replay(&scene.id, visit));
  assert(edges.replay(&ob.id, visit));
  assert(visits == 1);
  UndoOwnerMap owners;
  topology.remember(&owners);
  UndoOwnerEdges next;
  assert(topology.match(&main, nullptr, nullptr, nullptr, nullptr, &next) == &owners);
  assert(!next.replay(&scene.id, visit) && next.links.empty());
  BKE_undo_owner_map_free(&owners);
  topology.clear();
}
""")


def test_history_index_transfer(tmp_path):
    native(tmp_path, r"""
#include "undo_work_stubs.hh"
using namespace blender;
int main()
{
  undo_tabs::HistoryRuns<Chunk> cache;
  uint64_t words[] = {0, 42, 0, 71};
  Chunk saved[] = {{saved + 1, 1, reinterpret_cast<char *>(words), 16},
                   {nullptr, 70000, reinterpret_cast<char *>(words + 2), 16}};
  undo_tabs::RunIndex<Chunk> index;
  assert(index.build(saved, 8));
  cache.remember(8, saved, std::move(index));
  assert(cache.take(8, saved, index));
  assert(index.find(1) == saved && index.find(70000) == saved + 1);
  assert(!cache.take(8, saved, index));
  cache.remember(8, saved, std::move(index));
  assert(!cache.take(9, saved, index));
  index = {};
  assert(index.build(saved, 8));
  cache.remember(8, saved, std::move(index));
  assert(!cache.take(8, saved + 1, index));
  index = {};
  assert(index.build(saved, 65536));
  cache.remember(8, saved, std::move(index));
  assert(!cache.take(8, saved, index));
}
""")
