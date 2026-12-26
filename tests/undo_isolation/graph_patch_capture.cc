/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Cold scattered-input benchmark. Exercise the production pointer index, typed slot
 * image and difference. No Blender libraries, evaluation, RNA or builder timings. */
#include "graph_patch_diff.hh"
#include "graph_patch_passes.hh"

#include <algorithm>
#include <cassert>
#include <chrono>
#include <cstdio>
#include <memory>
#include <random>

using namespace blender::deg::patch;
template<class T> struct Vector : std::vector<T> {
  void append(T v)
  {
    this->push_back(v);
  }
  bool is_empty() const
  {
    return this->empty();
  }
};

struct ID {
  uint32_t uid;
  char header[180];
  ID *data = nullptr;
  char props[280];
  ID *parent = nullptr;
  char layout[576];
  ID *material = nullptr;
  char runtime[736];
  ID *collection = nullptr;
  std::vector<ID *> links;
};
struct Row {
  ID *id;
  Shape shape;
  ID *node = nullptr, *flags = nullptr;
  int base = -1, old_base = -1;
  CopyState copy = CopyState::Expanded;
};
struct Plan {
  int mode_changes = 0;
  const Row *culprit = nullptr;
  Vector<const Row *> removed, membership_changes;
  Vector<Row *> added;
};
struct Snapshot {
  int layer = 1;
  int64_t operations = 1200000;
  Vector<ID *> slots, bases;
  Vector<Row> rows;
  Index index;
  std::string links;

  bool expired() const
  {
    return false;
  }

  Row *find(ID *id)
  {
    int i = index.find(id);
    return i < 0 ? nullptr : &rows[i];
  }

  Row &push(ID *id, Kind kind)
  {
    index.add(id, rows.size());
    rows.append({id, {id->uid, kind, id->data, id->parent}});
    return rows.back();
  }

  void capture(ID *scene, const std::vector<ID *> &objects, bool extra)
  {
    rows.clear();
    bases.clear();
    slots.clear();
    rows.reserve(60000);
    index.reset(60000);
    push(scene, Kind::Root);
    links.clear();
    const PropertyPath platform{nullptr, "dt_platform", 1, -1};
    int position = 0;
    for (ID *id : scene->links) {
      const PropertyPath element{&platform, position < 251 ? "parts" : "animations", 2, position};
      if (position < 251)
        PropertyPath{&element, "collection", 3, -1}.link(links, id, id->uid);
      else if (position < 281)
        PropertyPath{&element, "action", 3, -1}.link(links, id, id->uid);
      else if (position < 291) {
        const PropertyPath item{&platform, "parts", 2, position - 281};
        const PropertyPath slot{&item, "paint_slots", 2, 0};
        PropertyPath{&slot, "material", 3, -1}.link(links, id, id->uid);
      }
      ++position;
      if (find(id))
        continue;
      if (!id->collection) {
        push(id, Kind::Root);
        continue;
      }
      push(id, Kind::Collection).shape.expanded = true;
      for (size_t i = 0; i < id->links.size(); ++i) {
        /* Live-list lookahead for the scattered fields in this fixture.
         * Its object layout and ID-property tree are smaller than DNA. */
        if (i + 12 < id->links.size()) {
          ID *next = id->links[i + 12];
          warm(next);
          warm(&next->data);
          warm(&next->parent);
          warm(&next->links);
          index.prefetch(next);
        }
        if (i + 8 < id->links.size()) {
          if (ID *me = id->links[i + 8]->data) {
            warm(me);
            warm(&me->data);
            warm(&me->parent);
            warm(&me->material);
            index.prefetch(me);
          }
        }
        ID *ob = id->links[i];
        if (!extra && ob == objects.back())
          continue;
        Row &r = push(ob, Kind::Object);
        r.shape.deep = id;
        r.shape.first = slots.size();
        for (ID *link : ob->links) {
          PropertyPath{nullptr, "finish", 3, -1}.link(links, link, link->uid);
          slots.append(link);
        }
        r.shape.count = slots.size() - r.shape.first;
        if (ob->data && !find(ob->data)) {
          Row &mesh = push(ob->data, Kind::Mesh);
          mesh.shape.first = slots.size();
          mesh.shape.mesh_user = true;
          mesh.shape.count = 1;
          ID *ma = ob->data->material;
          slots.append(ma);
          if (!find(ma)) {
            push(ma, Kind::Material);
            push(ma->data, Kind::Shader);
            if (ma->data->data)
              push(ma->data->data, Kind::Image);
          }
        }
      }
    }
    for (size_t i = 0; i < objects.size(); ++i) {
      if (i + 12 < objects.size())
        index.prefetch(objects[i + 12]);
      ID *ob = objects[i];
      if (!extra && ob == objects.back())
        continue;
      find(ob)->base = bases.size();
      bases.append(ob);
    }
    for (Row &row : rows) {
      if (row.shape.deep) {
        assert(find(static_cast<ID *>(const_cast<void *>(row.shape.deep)))->shape.expanded);
        row.shape.collection = row.shape.deep;
      }
    }
  }
};

int main()
{
  constexpr int n = 59823;
  std::mt19937 gen(42);
  std::vector<std::unique_ptr<ID>> pool;
  for (int i = 0; i < n; ++i)
    pool.emplace_back(std::make_unique<ID>());
  std::shuffle(pool.begin(), pool.end(), gen);
  int cursor = 0;
  auto take = [&](int count) {
    std::vector<ID *> result;
    while (count--) {
      auto &p = pool[cursor++];
      p->uid = cursor;
      result.push_back(p.get());
    }
    return result;
  };
  ID *scene = take(1)[0];
  auto objects = take(29339), groups = take(251), meshes = take(27883), materials = take(823),
       trees = take(823), images = take(661), actions = take(30), other = take(12);
  assert(cursor == n);
  for (int i = 0; i < 823; ++i) {
    materials[i]->data = trees[i];
    if (i < 661)
      trees[i]->data = images[i];
  }
  for (int i = 0; i < int(meshes.size()); ++i)
    meshes[i]->material = materials[i % 823];
  for (ID *g : groups) {
    g->collection = g;
    scene->links.push_back(g);
  }
  for (auto id : actions)
    scene->links.push_back(id);
  for (int i = 0; i < 10; ++i)
    scene->links.push_back(materials[i]);
  for (auto id : other)
    scene->links.push_back(id);
  for (int i = 0; i < 29339; ++i) {
    ID *ob = objects[i];
    if (i >= 67)
      ob->data = meshes[(i - 67) % meshes.size()];
    if (i)
      ob->parent = objects[i >= 67 && i < 5067 ? 1 + i % 30 : 0];
    groups[i % 251]->links.push_back(ob);
    if (i < 10)
      ob->links.push_back(materials[i]);
  }
  std::vector<unsigned char> evict(128 << 20);
  volatile unsigned char *bytes = evict.data();
  using Clock = std::chrono::steady_clock;
  Snapshot a, b;
  a.capture(scene, objects, false);
  for (Row &r : a.rows)
    r.node = r.id;
  std::vector<double> capture, total;
  for (int trial = 0; trial < 25; ++trial) {
    Plan plan;
    for (size_t i = 0; i < evict.size(); i += 64)
      bytes[i] = trial;
    auto start = Clock::now();
    b.capture(scene, objects, true);
    auto cut = Clock::now();
    assert(a.links == b.links);
    const char *error = difference(a, b, plan);
    assert(!error && plan.added.size() == 1 && plan.removed.empty() && b.rows.size() == n);
    auto end = Clock::now();
    capture.push_back(std::chrono::duration<double, std::milli>(cut - start).count());
    total.push_back(std::chrono::duration<double, std::milli>(end - start).count());
  }
  std::sort(capture.begin(), capture.end());
  std::sort(total.begin(), total.end());
  std::printf(
      "cold rows=%d median_capture_ms=%.3f ns_per_id=%.1f capture_diff_ms=%.3f p95_ms=%.3f\n",
      n,
      capture[12],
      capture[12] * 1e6 / n,
      total[12],
      total[23]);
}
