/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Included inside namespace blender with the current partial restore state. */
#include "undo_tabs_reader_slots.hh"

/* A batch can publish selection alongside Scene bases. Compare the full
 * Object and DATA, substituting only recalc, the two selection bits and
 * (for a relocated leaf) the independently verified data slot. */
static bool undo_tabs_selection_only(ID &id,
                                    const UndoTabReuse::Runs &runs,
                                    const char **selection,
                                    bool relocated = false)
{
  using namespace undo_tabs;
  if (!selection || id.id_type() != ID_OB || id.asset_data || id.override_library ||
      id_cast<Object *>(&id)->mode)
  {
    return false;
  }
  const auto &a = *runs.source, &b = *runs.target;
  const char *x = id_start(a, id, sizeof(Object));
  const char *y = id_start(b, id, sizeof(Object), relocated ? Cursor::address(&b) : 0);
  if (!x || !y || a.size != b.size || x - a.buf != y - b.buf ||
      !selection_delta(x, y, offsetof(Object, flag), OB_SELECT) ||
      !selection_delta(x, y, offsetof(Object, base_flag), BASE_SELECTED))
  {
    return false;
  }
  const size_t h = x - a.buf;
  char body[sizeof(Object)];
  memcpy(body, x, sizeof(body));
  memcpy(body + recalc_begin, y + recalc_begin, recalc_end - recalc_begin);
  if (relocated) {
    memcpy(body + offsetof(Object, data), y + offsetof(Object, data), sizeof(Object::data));
  }
  for (size_t at : {offsetof(Object, flag), offsetof(Object, base_flag)}) {
    memcpy(body + at, y + at, sizeof(short));
  }
  if (memcmp(body, y, sizeof(body)) || memcmp(a.buf, b.buf, 8) ||
      memcmp(a.buf + 16, b.buf + 16, h - 16) ||
      memcmp(x + sizeof(body), y + sizeof(body), a.size - h - sizeof(body)) || !same_tail(runs))
  {
    return false;
  }
  *selection = y;
  return true;
}

/* A resurrected mesh and object can both be at new addresses on the
 * next walk. For a leaf or a plain object whose only edge is data, compare
 * BOTH BHeads by UID and the data slot against the corresponding UID's
 * BHead in EACH file. A recycled numeric address alone proves nothing. */
static bool undo_tabs_relocated_leaf(ID &id,
                                     const UndoTabReuse::Membership &index,
                                     const bool witnessed,
                                     const char **selection)
{
  using namespace undo_tabs;
  const bool object = id.id_type() == ID_OB;
  if ((!object && id.id_type() != ID_ME) || id.asset_data || !index.a.matches(id)) {
    return false;
  }
  const auto *a = index.a.find(id.session_uid), *b = index.b.find(id.session_uid);
  ID *data = object ? id_cast<Object *>(&id)->data : nullptr;
  const bool slots = !object && reinterpret_cast<const Mesh *>(&id)->totcol > 0;
  if (!b || (!witnessed && index.b.matches(id) && (!data || index.b.matches(*data)) &&
             (!slots || index.a.equal_run(index.b, id.session_uid)))) {
    return false;
  }
  int links = 0;
  if (!UndoTopology::plain_links(&id, [&](const void *p) { links += p != nullptr; })) {
    return false;
  }
  const size_t size = object ? sizeof(Object) : sizeof(Mesh);
  const char *body = id_start(*a, id, size);
  const char *target = id_start(*b, id, size, Cursor::address(b));
  if (!body || !target || body - a->buf != target - b->buf) {
    return false;
  }
  /* A duplicated mesh and Key may both move on resurrection. The witness
   * covers the mesh bytes and private DATA. Verify its sole external edge
   * and the reciprocal owner in each address space, without following a
   * file pointer. The Key payload still has its own reader decision. */
  if (!object && witnessed && !slots && links == 1) {
    const Key *key = reinterpret_cast<const Mesh *>(&id)->key;
    if (!key || key->from != &id || !index.a.matches(key->id) || ID_IS_LINKED(&key->id) ||
        key->id.override_library || ID_IS_OVERRIDE_LIBRARY_VIRTUAL(&key->id))
      return false;
    auto paired = [&](const Cursor &file) {
      const auto *owner = file.find(id.session_uid), *partner = file.find(key->id.session_uid);
      if (!owner || !partner)
        return false;
      const uint64_t m = Cursor::address(owner), k = Cursor::address(partner);
      const char *me = id_start(*owner, id, sizeof(Mesh), m);
      const char *ke = id_start(*partner, key->id, sizeof(Key), k);
      return m != k && me && ke && !memcmp(me + offsetof(Mesh, key), &k, sizeof(k)) &&
             !memcmp(ke + offsetof(Key, from), &m, sizeof(m));
    };
    return paired(index.a) && paired(index.b) && (!index.previous || paired(*index.previous));
  }
  if (slots || links != int(data != nullptr)) {
    if (!slots) {
      return false;
    }
    const auto &mesh = *reinterpret_cast<const Mesh *>(&id);
    /* plain_links covers texcomesh and key as well. A non-null edge
     * outside the slot array requires the ordinary full link check. */
    for (int i = 0; i < mesh.totcol; ++i) {
      if (!mesh.mat[i]) {
        continue;
      }
      --links;
      const ID &material = mesh.mat[i]->id;
      if (!index.a.matches(material)) {
        return false;
      }
      if (witnessed && index.previous) {
        const auto *prior = index.previous->find(material.session_uid);
        const auto *next = index.b.find(material.session_uid);
        if (!prior || !next || Cursor::address(prior) != Cursor::address(next)) {
          return false;
        }
      }
    }
    return links == 0 && undo_tabs_same_slots(mesh, index, *a, *b, body - a->buf, witnessed);
  }
  const size_t h = size_t(body - a->buf);
  /* Without two exact pairs, skip only BHead.old and the recalc words. */
  if (!witnessed && (a->size != b->size || memcmp(a->buf, b->buf, 8) ||
                     memcmp(a->buf + 16, b->buf + 16, h + recalc_begin - 16)))
  {
    return false;
  }
  const size_t tail = h + recalc_end;
  if (object) {
    /* Even a byte-exact witness cannot identify a recycled address.
     * Check the slot against both UID indexes, including a null slot. */
    const auto *other = data ? index.b.find(data->session_uid) : nullptr;
    if (data && (!other || !index.a.matches(*data))) {
      return false;
    }
    const size_t slot = h + offsetof(Object, data);
    const uint64_t key = other ? Cursor::address(other) : 0;
    if (memcmp(a->buf + slot, &data, sizeof(data)) || memcmp(b->buf + slot, &key, sizeof(key))) {
      return false;
    }
    if (!witnessed && (memcmp(a->buf + tail, b->buf + tail, slot - tail) ||
                       memcmp(a->buf + slot + 8, b->buf + slot + 8, a->size - slot - 8)))
    {
      return undo_tabs_selection_only(id, {a, b}, selection, true);
    }
    return witnessed || same_tail({a, b});
  }
  return witnessed || (!memcmp(a->buf + tail, b->buf + tail, a->size - tail) && same_tail({a, b}));
}

/* Embedded trees are DATA in the owner run. Like the owner, they have an
 * independent ID header. Compare the complete streams around both recalc
 * ranges, even across physical chunks. There is no exception for previews,
 * nodes, links or socket data. Never mutate live tags during batch planning. */
static bool undo_tabs_same_tree(
    const UndoTabReuse::Runs &runs, ID &id, size_t size, bNodeTree &tree, UndoTreeRecalc &result)
{
  using namespace undo_tabs;
  const char *body = id_start(*runs.source, id, size);
  if (!body || !id_start(*runs.target, id, size)) {
    return false;
  }
  const int64_t h = body - runs.source->buf;
  const auto ac = run_chunks(runs.source), bc = run_chunks(runs.target);
  const IdStream a(ac), b(bc);
  if (a.size != b.size || !ValuePlan::equal(a, b, 0, h + recalc_begin)) {
    return false;
  }
  WrittenBlock block{};
  for (int64_t at = h + int64_t(size); at < a.size; at = block.data_at + block.len) {
    if (!read_block(a, h, at, block)) {
      return false;
    }
    if (block.old != uint64_t(&tree)) {
      continue;
    }
    const int64_t start = h + recalc_end;
    const int64_t tail = block.data_at + recalc_end;
    ID stored{};
    if (block.code != BLO_CODE_DATA || block.nr != 1 || block.len != sizeof(bNodeTree) ||
        block.sdna != dna::sdna_struct_id_get<bNodeTree>() ||
        !b.read(block.data_at, &stored, sizeof(stored)) ||
        stored.session_uid != tree.id.session_uid ||
        !ValuePlan::equal(a, b, start, block.data_at + recalc_begin - start) ||
        !ValuePlan::equal(a, b, tail, a.size - tail))
    {
      return false;
    }
    result = {&tree.id, stored.recalc, stored.recalc_up_to_undo_push};
    return true;
  }
  return false;
}

#include "undo_tabs_reader_links.hh"
#include "undo_tabs_layer_swap.hh"
#include "undo_tabs_reader_preview.hh"

namespace undo_tabs {
static bool same_reader_output(const MemFileChunk &, const MemFileChunk &, ID &, size_t, bool);
static bool project_owned(ID &, const UndoTabReuse::Runs &, size_t, size_t,
                          UndoTabReuse::Projection &, const MemFile *);
}

bool BKE_undo_tabs_partial_try_reuse(ID &id,
                                     const ID & /*stored*/,
                                     bool &metadata_only,
                                     UndoTreeRecalc *tree_tags,
                                     const char *reader_refusal,
                                     const char **selection)
{
  if (selection) {
    *selection = nullptr;
  }
  auto &reuse = g_partial.reuse;
  metadata_only = false;
  auto refuse = [&](const char *why, const UndoTabReuse::Runs *pair = nullptr) {
    if (id.id_type() == ID_ME && reuse.clean_meshes.contains(id.session_uid)) {
      g_partial.mesh_caches.hold(id);
    }
    /* Profile the first refusal per type. Per-ID tracing also identifies
     * different causes within the same type. */
    if (UndoProfile::enabled() &&
        (reuse.profiled_refusals.add(id.id_type()) || std::getenv("MIXAR_UNDO_TRACE_IDS")))
    {
      std::string reason(why);
      if (pair && pair->source && pair->target) {
        const auto *type = BKE_idtype_get_info_from_id(&id);
        const char *body = type ? undo_tabs::id_start(*pair->source, id, type->struct_size) :
                                  nullptr;
        if (body) {
          reason += " " + undo_tabs::data_difference(*pair, body - pair->source->buf, true);
        }
      }
      std::fprintf(stderr,
                   "UNDO_PROFILE reuse_declined type=%.2s name=%s reason=%s\n",
                   id.name,
                   id.name + 2,
                   reason.c_str());
    }
    return false;
  };
  if (!reuse.ready && !(reuse.local_reader && reuse.dictionary)) {
    return refuse(reuse.declined ? reuse.declined : "no live proof");
  }
  if (reuse.mode_blocked && reuse.mode_reload.contains(id.session_uid)) {
    return refuse("mode session");
  }
  if (reader_refusal) {
    return refuse(reader_refusal);
  }
  /* Only the batch provides a selection output. It can leave all layer
   * addresses intact when cursor, tool links, bases and embedded DATA
   * already match. Full reads still require native global remapping. */
  if (selection && !reuse.membership && reuse.batch_scene && &reuse.batch_scene->id == &id)
  {
    const auto *pair = reuse.changed.lookup_ptr(id.session_uid);
    if (!pair || (undo_tabs::same_except_tags(*pair->source, *pair->target, id, sizeof(Scene)) &&
                  undo_tabs::same_tail(*pair)))
    {
      metadata_only = true;
      reuse.reused++;
      return true;
    }
    if (reuse.multi || !reuse.batch_scene->view_layers.is_single()) {
      return refuse("layer content", pair);
    }
  }
  if (id.id_type() == ID_SCE || id.id_type() == ID_LI || ID_IS_LINKED(&id)) {
    return refuse("native preserve");
  }
  if (reuse.membership) {
    const auto &index = *reuse.membership;
    const bool limited = reuse.leaf_only.contains(id.session_uid);
    const bool witnessed = reuse.witnessed.contains(id.session_uid);
    const bool leaf = !reuse.library_mismatch && !ID_IS_OVERRIDE_LIBRARY_VIRTUAL(&id) &&
                      undo_tabs_relocated_leaf(id, index, witnessed || limited, selection);
    if (reuse.library_mismatch && (id.override_library || ID_IS_OVERRIDE_LIBRARY_VIRTUAL(&id) ||
                                   !index.a.matches(id) || !index.b.matches(id)))
    {
      return refuse("library dependency");
    }
    bool proven = leaf || witnessed;
    if (!leaf) {
      const char *reason = "outgoing UID or address";
      const auto *previous = limited ? index.previous.get() : nullptr;
      if (!undo_tabs_links_match(id, index, &reason, previous)) {
        return refuse(reason);
      }
      /* Even on a collision elsewhere, require the same UID at every
       * referenced address in all three populations before using a witness. */
      proven |= previous != nullptr;
      if (!proven && !id.asset_data && !id.override_library &&
          !ID_IS_OVERRIDE_LIBRARY_VIRTUAL(&id) && (id.id_type() == ID_ME || id.id_type() == ID_OB) &&
          index.a.matches(id) && !index.b.matches(id))
      {
        /* No pins needed when the entire canonicalized live run already
         * matches the destination except for the owner's own BHead key. */
        const auto *a = index.a.find(id.session_uid), *b = index.b.find(id.session_uid);
        const size_t size = id.id_type() == ID_ME ? sizeof(Mesh) : sizeof(Object);
        proven = b && undo_tabs::same_relocated_owner(*a, *b, id, size) &&
                 undo_tabs::same_tail({a, b});
      }
    }
    if (proven) {
      if (!reuse.membership->a.matches(id) || ID_IS_LINKED(&id) ||
          BKE_undo_owner_map_lookup(g_partial.step_owners, id.session_uid) != g_partial.tab ||
          BKE_undo_owner_map_lookup(reuse.source_map, id.session_uid) != g_partial.tab ||
          BKE_undo_owner_map_lookup(reuse.live_map, id.session_uid) != g_partial.tab)
      {
        return refuse("ownership");
      }
      /* A complete pair of post-read witnesses can prove the whole
       * object even when private allocation keys no longer compare. */
      if (id.id_type() == ID_OB && (!selection || !*selection))
        reuse.equal_objects.add(id.session_uid);
      reuse.kept_groups += id.id_type() == ID_NT;
      metadata_only = true;
      reuse.reused++;
      return true;
    }
  }
  if (reuse.clean_meshes.contains(id.session_uid)) {
    metadata_only = reuse.try_reuse(id, g_partial.step_owners, g_partial.tab, true, true);
    return metadata_only || refuse("ownership");
  }
  bNodeTree *tree = bke::node_tree_from_id(&id);
  const bool tree_pending = tree && tree->id.recalc_after_undo_push;
  if (!tree_pending && reuse.try_reuse(id, g_partial.step_owners, g_partial.tab, false, true)) {
    return true;
  }
  UndoTabReuse::Runs runs{};
  UndoTabReuse::Projection projected;
  /* An orphan can change ownership without changing content. Keep the
   * native swap and user accounting. The complete data and link proof
   * only limits the extra component mask on that swap. */
  auto metadata_result = [&]() {
    if (!metadata_only && reuse.ready && reuse.membership && reuse.adjacent &&
        !reuse.library_mismatch && !reuse.mode_blocked && !id.recalc_after_undo_push &&
        !id.override_library && !ID_IS_OVERRIDE_LIBRARY_VIRTUAL(&id) &&
        (id.id_type() == ID_ME || id.id_type() == ID_KE || id.id_type() == ID_CU_LEGACY) &&
        reuse.membership->a.matches(id) && reuse.membership->b.matches(id))
    {
      reuse.equal_ids.add(id.session_uid);
    }
    return metadata_only || refuse("ownership");
  };
  if (reuse.membership) {
    const auto &index = *reuse.membership;
    if (!index.a.matches(id) || !index.b.matches(id)) {
      return refuse("owner UID or address", reuse.changed.lookup_ptr(id.session_uid));
    }
    runs = {index.a.find(id.session_uid), index.b.find(id.session_uid)};
    /* Project private allocations only after proving outgoing links in
     * both populations. The batch selection pointer must outlive this call. */
    if (!id.override_library && !ID_IS_OVERRIDE_LIBRARY_VIRTUAL(&id)) {
      const auto *info = BKE_idtype_get_info_from_id(&id);
      /* A constraint or automatic texture space may have written its cache
       * back since the push. Check the complete live run before flattening
       * DATA, and again after pairing private allocations below. */
      if (info && reuse.adjacent && !tree_pending &&
          (id.id_type() == ID_OB || id.id_type() == ID_CU_LEGACY || id.id_type() == ID_ME) &&
          undo_tabs::same_reader_output(*runs.source, *runs.target, id, info->struct_size, true) &&
          undo_tabs::same_tail(runs))
      {
        if (id.id_type() == ID_OB) {
          reuse.equal_objects.add(id.session_uid);
        }
        metadata_only = reuse.try_reuse(id, g_partial.step_owners, g_partial.tab, true, true);
        return metadata_result();
      }
      if (info && !index.a.equal_run(index.b, id.session_uid) &&
          !(undo_tabs::same_except_tags(*runs.source, *runs.target, id, info->struct_size) &&
            undo_tabs::same_tail(runs)) &&
          /* Selection metadata has a complete cheap proof. Do not flatten
           * a private stack just to copy two bits from the original run. */
          !undo_tabs_selection_only(id, runs, selection) &&
          undo_tabs::project_owned(id, runs, info->struct_size, 0, projected, reuse.to))
      {
        runs = projected.pair(id.session_uid);
      }
    }
  }
  else if (const auto *pair = reuse.changed.lookup_ptr(id.session_uid)) {
    runs = *pair;
  }
  const IDTypeInfo *type = BKE_idtype_get_info_from_id(&id);
  if (!runs.source && !reuse.membership && reuse.aligned) {
    /* An identical live encode includes the tree's three recalc words. */
    if (tree_pending) {
      if (!tree_tags) {
        return refuse("pending embedded tags");
      }
      *tree_tags = {&tree->id, tree->id.recalc, tree->id.recalc_up_to_undo_push};
    }
  }
  else if (!reuse.witnessed.contains(id.session_uid)) {
    if (!type || !runs.source || !runs.target) {
      return refuse("missing run");
    }
    const bool cache_equal = reuse.membership && reuse.adjacent && !projected.live.empty() &&
                             undo_tabs::same_reader_output(
                                 *runs.source, *runs.target, id, type->struct_size, true);
    if (tree_pending ||
        (!cache_equal && !undo_tabs::same_except_tags(
                             *runs.source, *runs.target, id, type->struct_size)) ||
        !undo_tabs::same_tail(runs))
    {
      if (id.override_library || ID_IS_OVERRIDE_LIBRARY_VIRTUAL(&id)) {
        return refuse("library override", &runs);
      }
      const bool proven = tree ?
                              tree_tags && undo_tabs_same_tree(
                                               runs, id, type->struct_size, *tree, *tree_tags) :
                              ((selection && *selection) || undo_tabs_selection_only(id, runs, selection));
      if (proven && selection && *selection && !projected.live.empty()) {
        /* Only the destination memfile outlives this projection. It has
         * the same selection bits, even when its DATA keys differ. */
        *selection = undo_tabs::id_start(*reuse.membership->b.find(id.session_uid),
                                        id, sizeof(Object));
        if (!*selection) {
          return refuse("selection binding");
        }
      }
      if (!proven && !undo_tabs::reader_preview(
                         reuse, id, runs, type->struct_size, tree, tree_tags, !projected.live.empty()))
      {
        /* Only after the membership reader verified all outgoing UID
         * bindings. The ordinary reader still installs the entire body. */
        if (reuse.membership && reuse.adjacent && !reuse.mode_blocked &&
            !reuse.library_mismatch && id.id_type() == ID_OB && !id.asset_data &&
            !id.recalc_after_undo_push && !id_cast<Object *>(&id)->mode)
        {
          undo_tabs::note_layer_swap(reuse, *id_cast<Object *>(&id), runs);
        }
        return refuse("content", &runs);
      }
    }
  }
  metadata_only = reuse.try_reuse(id, g_partial.step_owners, g_partial.tab, true, true);
  if (!metadata_only && !reuse.previews.empty() && reuse.previews.back().owner == &id) {
    reuse.previews.pop_back();
  }
  if (metadata_only && reuse.membership && id.id_type() == ID_OB &&
      !projected.live.empty() &&
      undo_tabs::same_reader_output(*runs.source, *runs.target, id, sizeof(Object), reuse.adjacent) &&
      undo_tabs::same_tail(runs))
  {
    reuse.equal_objects.add(id.session_uid);
  }
  return metadata_result();
}
