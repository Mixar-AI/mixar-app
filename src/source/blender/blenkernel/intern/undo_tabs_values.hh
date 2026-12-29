/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <initializer_list>
#include "BLO_undo_array.hh"
#include "undo_tabs_positions.hh"

namespace blender::undo_tabs {

/* Decode native blocks privately. Never transplant ownership, list heads,
 * runtime caches or callbacks from a temporary ID. The graph may reference
 * those suballocations directly. Only exchange certified value fields. */
struct ValuePlan {
  struct Write {
    char *dst;
    std::vector<char> data;
  };
  struct Tree : EvaluationTags {
    bNodeTree *tree = nullptr;
    std::vector<bNodeSocket *> sockets;
  };
  std::vector<Write> writes;
  size_t preview_writes = 0;
  std::vector<PositionPatch> positions;
  std::vector<Tree> trees;
  Set<ID *> owners;
  bool reordered = false;

  /* Use the exact SDNA type and a live pointer reached from this owner.
   * Never use a recorded address as a live pointer. Compare all other
   * serialized bytes, even in the block containing the change. */
  template<class T>
  bool fields(const WrittenBlock &block,
              T &live,
              std::vector<char> &a,
              std::vector<char> &b,
              std::initializer_list<Field> allowed,
              uint32_t uid = 0)
  {
    if (!bindings.matches(uid, block.old, uint64_t(&live)) ||
        block.sdna != dna::sdna_struct_id_get<T>() || block.len != sizeof(T) || block.nr != 1)
    {
      return false;
    }
    auto release = [](void *data) { MEM_delete_void(data); };
    std::unique_ptr<void, decltype(release)> decoded(
        BLO_undo_read_value(block.sdna, b.data(), b.size()), release);
    if (!decoded) {
      return false;
    }
    for (Field f : allowed) {
      char *from = a.data() + f.offset, *to = static_cast<char *>(decoded.get()) + f.offset;
      if (memcmp(from, to, f.size)) {
        char *dst = reinterpret_cast<char *>(&live) + f.offset;
        if (memcmp(dst, from, f.size)) {
          return false;
        }
        writes.push_back({dst, std::vector<char>(to, to + f.size)});
        memcpy(from, to, f.size);
      }
    }
    return a == b;
  }

#define MIXAR_UNDO_VALUE(T, member) \
  Field \
  { \
    offsetof(T, member), sizeof(T::member) \
  }
  bool stage_block(ID &owner,
                   const WrittenBlock &block,
                   std::vector<char> &a,
                   std::vector<char> &b,
                   Tree &embedded)
  {
    if (block.old == uint64_t(&owner)) {
      switch (owner.id_type()) {
        case ID_MA:
          return fields(block,
                        *id_cast<Material *>(&owner),
                        a,
                        b,
                        {MIXAR_UNDO_VALUE(Material, r),
                         MIXAR_UNDO_VALUE(Material, g),
                         MIXAR_UNDO_VALUE(Material, b),
                         MIXAR_UNDO_VALUE(Material, a),
                         MIXAR_UNDO_VALUE(Material, roughness),
                         MIXAR_UNDO_VALUE(Material, metallic)});
        case ID_LA:
          /* light_blend_write computes this compatibility field on its copy.
           * It has no live semantics and needn't equal the live deprecated field. */
          memcpy(a.data() + offsetof(Light, energy_deprecated),
                 b.data() + offsetof(Light, energy_deprecated),
                 sizeof(Light::energy_deprecated));
          return fields(block,
                        *id_cast<Light *>(&owner),
                        a,
                        b,
                        {MIXAR_UNDO_VALUE(Light, r),
                         MIXAR_UNDO_VALUE(Light, g),
                         MIXAR_UNDO_VALUE(Light, b),
                         MIXAR_UNDO_VALUE(Light, energy)});
        case ID_CA:
          return fields(block,
                        *id_cast<Camera *>(&owner),
                        a,
                        b,
                        {MIXAR_UNDO_VALUE(Camera, lens),
                         MIXAR_UNDO_VALUE(Camera, ortho_scale),
                         MIXAR_UNDO_VALUE(Camera, clip_start),
                         MIXAR_UNDO_VALUE(Camera, clip_end)});
        case ID_WO:
          return fields(block,
                        *id_cast<World *>(&owner),
                        a,
                        b,
                        {MIXAR_UNDO_VALUE(World, horr),
                         MIXAR_UNDO_VALUE(World, horg),
                         MIXAR_UNDO_VALUE(World, horb)});
        default:
          return false;
      }
    }
    /* Undo serializes both preview generations. Restore them exactly,
     * leaving pixels, dimensions and render restart flags to the reader. */
    if (block.sdna == dna::sdna_struct_id_get<PreviewImage>()) {
      PreviewImage *preview = BKE_previewimg_id_get(&owner);
      const size_t before = writes.size();
      if (!preview || ((preview->flag[0] | preview->flag[1]) & PRV_RENDERING) ||
          !fields(block, *preview, a, b,
                  {MIXAR_UNDO_VALUE(PreviewImage, changed_timestamp)}, owner.session_uid))
      {
        return false;
      }
      /* Generation counters are not shader inputs. Restore the saved
       * values without adding synthetic shading or geometry tags. */
      preview_writes += writes.size() - before;
      return true;
    }
    if (owner.id_type() == ID_OB) {
      Object &ob = *id_cast<Object *>(&owner);
      /* The active graph writes these two displayed scalar values back
       * alongside the driven property. Keep the FCurve, its driver, targets
       * and the graph's callback bindings in place. Any flag, expression,
       * link or other DATA change still requires its own proof. */
      if (ob.adt && (block.sdna == dna::sdna_struct_id_get<ChannelDriver>() ||
                     block.sdna == dna::sdna_struct_id_get<DriverVar>()))
      {
        const char *policy = std::getenv("MIXAR_UNDO_DRIVER_VALUES");
        if (policy && !strcmp(policy, "0")) {
          return false;
        }
        for (FCurve &curve : ob.adt->drivers) {
          if (!curve.driver) {
            continue;
          }
          if (block.old == uint64_t(curve.driver)) {
            return fields(block, *curve.driver, a, b,
                          {MIXAR_UNDO_VALUE(ChannelDriver, curval)}, owner.session_uid);
          }
          for (DriverVar &var : curve.driver->variables) {
            if (block.old == uint64_t(&var)) {
              return fields(block, var, a, b,
                            {MIXAR_UNDO_VALUE(DriverVar, curval)}, owner.session_uid);
            }
          }
        }
        return false;
      }
      if (block.sdna == dna::sdna_struct_id_get<PointCache>() && block.nr == 1 &&
          block.len == sizeof(PointCache))
      {
        /* The depsgraph marks even disabled physics outdated. These bits
         * are exposed to RNA and can cause frame deletion. Restore them
         * exactly on an empty local cache. Leave any stored simulation,
         * sharing, bake, external source or setting change to the reader. */
        auto stage_cache = [&](PointCache &cache) {
          constexpr int redo = int(PTCACHE_OUTDATED) | int(PTCACHE_FRAMES_SKIPPED);
          constexpr int allowed = redo | int(PTCACHE_FLAG_INFO_DIRTY);
          static_assert(sizeof(PointCache::flag) == sizeof(int));
          int x, y;
          constexpr size_t at = offsetof(PointCache, flag);
          memcpy(&x, a.data() + at, sizeof(x));
          memcpy(&y, b.data() + at, sizeof(y));
          if (!bindings.matches(owner.session_uid, block.old, uint64_t(&cache)) ||
              ((int(cache.flag) | x | y) & ~allowed) || ((int(cache.flag) ^ x) & redo) ||
              !cache.mem_cache.is_empty() || cache.edit || cache.last_exact || cache.last_valid ||
              cache.totpoint || cache.simframe)
          {
            return false;
          }
          memcpy(a.data() + at, &y, sizeof(y));
          if (a != b) {
            return false;
          }
          char *dst = reinterpret_cast<char *>(&cache.flag);
          writes.push_back({dst, std::vector<char>(b.data() + at, b.data() + at + sizeof(y))});
          return true;
        };
        if (ob.soft && ob.soft->shared) {
          for (PointCache &cache : ob.soft->shared->ptcaches) {
            if (stage_cache(cache)) {
              return true;
            }
          }
        }
        for (ModifierData &md : ob.modifiers) {
          if (md.type == eModifierType_Cloth && !(md.flag & eModifierFlag_SharedCaches)) {
            for (PointCache &cache : reinterpret_cast<ClothModifierData &>(md).ptcaches) {
              if (stage_cache(cache)) {
                return true;
              }
            }
          }
        }
        return false;
      }
      for (ModifierData &md : ob.modifiers) {
        if (!bindings.matches(owner.session_uid, block.old, uint64_t(&md))) {
          continue;
        }
        if (md.type == eModifierType_Bevel && block.len == sizeof(BevelModifierData)) {
          /* MOD_bevel::is_disabled depends on width == 0. */
          float x, y;
          memcpy(&x, a.data() + offsetof(BevelModifierData, value), sizeof(x));
          memcpy(&y, b.data() + offsetof(BevelModifierData, value), sizeof(y));
          return x != 0 && y != 0 &&
                 fields(block,
                        reinterpret_cast<BevelModifierData &>(md),
                        a,
                        b,
                        {MIXAR_UNDO_VALUE(BevelModifierData, value)},
                        owner.session_uid);
        }
        if (md.type == eModifierType_Solidify) {
          return fields(block,
                        reinterpret_cast<SolidifyModifierData &>(md),
                        a,
                        b,
                        {MIXAR_UNDO_VALUE(SolidifyModifierData, offset)},
                        owner.session_uid);
        }
        return false;
      }
      for (bConstraint &con : ob.constraints) {
        if (bindings.matches(owner.session_uid, block.old, uint64_t(&con)) &&
            con.type == CONSTRAINT_TYPE_LOCLIKE)
        {
          return fields(
              block, con, a, b, {MIXAR_UNDO_VALUE(bConstraint, enforce)}, owner.session_uid);
        }
      }
    }
    if (owner.id_type() == ID_KE) {
      for (KeyBlock &key : id_cast<Key *>(&owner)->block) {
        if (block.old == uint64_t(&key)) {
          return fields(block, key, a, b, {MIXAR_UNDO_VALUE(KeyBlock, curval)});
        }
      }
    }
    if (embedded.tree && owner.id_type() == ID_MA) {
      for (bNode &node : embedded.tree->nodes) {
        if (strcmp(node.idname, "ShaderNodeBsdfPrincipled")) {
          continue;
        }
        for (bNodeSocket &sock : node.inputs) {
          if (!sock.default_value ||
              !bindings.matches(owner.session_uid, block.old, uint64_t(sock.default_value))) {
            continue;
          }
          embedded.sockets.push_back(&sock);
          if (sock.type == SOCK_FLOAT &&
              (!strcmp(sock.identifier, "Roughness") || !strcmp(sock.identifier, "Metallic")))
          {
            return fields(block,
                          *static_cast<bNodeSocketValueFloat *>(sock.default_value),
                          a,
                          b,
                          {MIXAR_UNDO_VALUE(bNodeSocketValueFloat, value)},
                          owner.session_uid);
          }
          if (sock.type == SOCK_RGBA && !strcmp(sock.identifier, "Base Color")) {
            return fields(block,
                          *static_cast<bNodeSocketValueRGBA *>(sock.default_value),
                          a,
                          b,
                          {MIXAR_UNDO_VALUE(bNodeSocketValueRGBA, value)},
                          owner.session_uid);
          }
          return false;
        }
      }
    }
    return false;
  }
#undef MIXAR_UNDO_VALUE

  /* Compare unchanged arrays directly in their borrowed chunks, including
   * shape-key geometry. Individual struct writes can straddle chunks. */
  static bool equal(const IdStream &a, const IdStream &b, int64_t pos, int64_t len)
  {
    auto span = [](const IdStream &s, int64_t at, int64_t &n) {
      const int64_t i = std::upper_bound(s.starts.begin(), s.starts.end(), at) - s.starts.begin() -
                        1;
      const int64_t offset = at - s.starts[i];
      n = std::min(n, int64_t(s.chunks[i]->size) - offset);
      return s.chunks[i]->buf + offset;
    };
    while (len > 0) {
      int64_t n = len;
      const char *x = span(a, pos, n);
      const char *y = span(b, pos, n);
      if (n <= 0 || (x != y && memcmp(x, y, n))) {
        return false;
      }
      pos += n;
      len -= n;
    }
    return true;
  }

  /* build_materials adds one edge per non-null slot. A permutation
   * preserves the complete edge multiset and every ID user count. Resolve
   * exclusively through the live array, never through a saved pointer. */
  bool slots(Mesh &mesh, const WrittenBlock &x, const IdStream &a, const IdStream &b)
  {
    if (x.sdna != 0 || x.nr != 1 || !mesh.mat ||
        !bindings.matches(mesh.id.session_uid, x.old, uint64_t(mesh.mat)) || mesh.totcol < 2 ||
        x.len != int64_t(mesh.totcol) * 8)
    {
      return false;
    }
    std::vector<char> bytes(x.len);
    if (!a.read(x.data_at, bytes.data(), x.len) || memcmp(mesh.mat, bytes.data(), x.len) ||
        !b.read(x.data_at, bytes.data(), x.len))
    {
      return false;
    }
    std::vector<uint64_t> live(mesh.totcol), target(mesh.totcol);
    memcpy(live.data(), mesh.mat, x.len);
    memcpy(target.data(), bytes.data(), x.len);
    std::sort(live.begin(), live.end());
    std::sort(target.begin(), target.end());
    if (live != target) {
      return false;
    }
    reordered = true;
    writes.push_back({reinterpret_cast<char *>(mesh.mat), std::move(bytes)});
    return true;
  }

  /* Only called when the common whole-run comparison failed. Object DNA
   * has a separate transform proof. Compare DATA after it in that case. */
  bool stage(ID &owner,
             const UndoTabReuse::Runs &runs,
             int64_t header,
             const UndoTabReuse *reuse = nullptr,
             bool capture_tree = false)
  {
    if (owner.override_library || ID_IS_LINKED(&owner)) {
      return false;
    }
    const auto ac = run_chunks(runs.source), bc = run_chunks(runs.target);
    IdStream source(ac), target(bc);
    if (source.size != target.size) {
      return false;
    }
    Tree embedded;
    bNodeTree *tree = bke::node_tree_from_id(&owner);
    const size_t initial = writes.size() - preview_writes;
    WrittenBlock x{}, y{}, previous{};
    const size_t prior_positions = positions.size();
    bool tree_dirty = false;
    for (int64_t at = 0; at < source.size; at = x.data_at + x.len) {
      previous = x;
      if (!read_block(source, header, at, x) || !read_block(target, header, at, y) ||
          x.code != y.code || x.old != y.old || x.len != y.len || x.nr != y.nr || x.sdna != y.sdna)
      {
        return false;
      }
      if (!at && owner.id_type() == ID_OB) {
        continue;
      }
      const bool is_tree = tree && x.old == uint64_t(tree);
      if (!is_tree && equal(source, target, x.data_at, x.len)) {
        continue;
      }
      if (at && owner.id_type() == ID_ME && slots(*id_cast<Mesh *>(&owner), x, source, target)) {
        continue;
      }
      /* Reject changed raw data and arrays before allocating scratch. */
      if (x.nr != 1 || x.sdna <= 0 || x.len > 65536) {
        return false;
      }
      std::vector<char> a(x.len), b(y.len);
      if (!source.read(x.data_at, a.data(), x.len) || !target.read(y.data_at, b.data(), y.len)) {
        return false;
      }
      if (is_tree) {
        if (x.len != sizeof(bNodeTree) || x.nr != 1 ||
            x.sdna != dna::sdna_struct_id_get<bNodeTree>() ||
            memcmp(a.data() + offsetof(ID, session_uid), &tree->id.session_uid, 4))
        {
          return false;
        }
        embedded.tree = tree;
        embedded.read(b.data());
        tree_dirty = a != b;
      }
      if (!at || is_tree) {
        if (x.len < int64_t(sizeof(ID))) {
          return false;
        }
        memcpy(a.data() + recalc_begin, b.data() + recalc_begin, recalc_end - recalc_begin);
      }
      if (at && owner.id_type() == ID_ME && reuse && x.len == sizeof(AttributeArray) &&
          x.sdna == dna::sdna_struct_id_get<AttributeArray>() &&
          (same_array(*reuse->from, *reuse->to, a.data(), b.data()) ||
           PositionPatch::stage(positions, *id_cast<Mesh *>(&owner), source, previous,
                                *reuse->to, a.data(), b.data())))
      {
        continue;
      }
      if (a != b && !stage_block(owner, x, a, b, embedded)) {
        return false;
      }
    }
    if (tree_dirty || !embedded.sockets.empty() || (capture_tree && embedded.tree)) {
      trees.push_back(std::move(embedded));
    }
    if (tree_dirty || writes.size() - preview_writes != initial ||
        positions.size() != prior_positions)
    {
      owners.add(&owner);
    }
    return true;
  }

  void publish(Main &main)
  {
    for (const auto &patch : positions) {
      patch.publish();
    }
    for (const auto &w : writes) {
      memcpy(w.dst, w.data.data(), w.data.size());
    }
    for (const Tree &item : trees) {
      for (bNodeSocket *socket : item.sockets) {
        BKE_ntree_update_tag_socket_property(item.tree, socket);
      }
      if (!item.sockets.empty()) {
        BKE_main_ensure_invariants(main, item.tree->id);
      }
    }
  }
};

}  // namespace blender::undo_tabs
