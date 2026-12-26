/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Included inside namespace blender with the current partial restore state. */
/* The material array is private DATA. Its elements, including null slots,
 * are ID keys. Read the array named by the owner, never follow a saved
 * pointer. Check every slot against this stream's UID index independently. */
static bool undo_tabs_mesh_slots(const Mesh &mesh,
                                 const IdStream &stream,
                                 int64_t h,
                                 const char *body,
                                 const undo_tabs::Cursor &index,
                                 WrittenBlock &array)
{
  decltype(Mesh::totcol) count;
  uint64_t key;
  memcpy(&count, body + offsetof(Mesh, totcol), sizeof(count));
  memcpy(&key, body + offsetof(Mesh, mat), sizeof(key));
  if (!key || count <= 0 || count != mesh.totcol || !mesh.mat) {
    return false;
  }
  WrittenBlock block{};
  bool found = false;
  for (int64_t at = h + sizeof(Mesh); at < stream.size; at = block.data_at + block.len) {
    if (!read_block(stream, h, at, block)) {
      return false;
    }
    if (block.old != key) {
      continue;
    }
    if (found || block.code != BLO_CODE_DATA || block.sdna || block.nr != 1 ||
        block.len != int64_t(count) * 8)
    {
      return false;
    }
    found = true;
    array = block;
    for (int i = 0; i < count; ++i) {
      const auto *ref = mesh.mat[i] ? index.find(mesh.mat[i]->id.session_uid) : nullptr;
      uint64_t value;
      if ((mesh.mat[i] && !ref) || !stream.read(block.data_at + int64_t(i) * 8, &value, 8) ||
          value != (ref ? undo_tabs::Cursor::address(ref) : 0))
      {
        return false;
      }
    }
  }
  return found;
}

/* Even without a pin, each material slot can be proved by UID. Exclude
 * only the two allocation keys and the individually verified slots from
 * the full comparison. Preserve the entire raw header and private tail. */
static bool undo_tabs_same_slots(const Mesh &mesh,
                                 const UndoTabReuse::Membership &index,
                                 const MemFileChunk &a,
                                 const MemFileChunk &b,
                                 int64_t h,
                                 bool witnessed)
{
  using namespace undo_tabs;
  const auto ac = run_chunks(&a), bc = run_chunks(&b);
  const IdStream x(ac), y(bc);
  WrittenBlock left{}, right{};
  if (!undo_tabs_mesh_slots(mesh, x, h, a.buf + h, index.a, left) ||
      !undo_tabs_mesh_slots(mesh, y, h, b.buf + h, index.b, right))
  {
    return false;
  }
  if (witnessed) {
    return true;
  }
  uint64_t key;
  memcpy(&key, a.buf + h + offsetof(Mesh, mat), sizeof(key));
  if (key != uint64_t(mesh.mat) &&
      !bindings.matches(mesh.id.session_uid, key, uint64_t(mesh.mat)))
  {
    return false;
  }
  const int64_t mat = h + offsetof(Mesh, mat);
  const int64_t array_key = left.data_at - h + 8;
  const int64_t end = left.data_at + left.len;
  return x.size == y.size && left.data_at == right.data_at &&
         ValuePlan::equal(x, y, 0, 8) &&
         ValuePlan::equal(x, y, 16, h + recalc_begin - 16) &&
         ValuePlan::equal(x, y, h + recalc_end, mat - h - recalc_end) &&
         ValuePlan::equal(x, y, mat + 8, array_key - mat - 8) &&
         ValuePlan::equal(x, y, array_key + 8, h - 16) &&
         ValuePlan::equal(x, y, end, x.size - end);
}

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
      id_cast<Object *>(&id)->type != OB_MESH || id_cast<Object *>(&id)->mode)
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

static bool undo_tabs_links_match(ID &id,
                                  const UndoTabReuse::Membership &index,
                                  const char **reason = nullptr,
                                  const undo_tabs::Cursor *previous = nullptr)
{
  /* A previous restore may have allocated a new address for a referenced
   * ID. Never carry a live link across a removal or a pointer rebind. */
  bNodeTree *tree = id.id_type() == ID_NT ? reinterpret_cast<bNodeTree *>(&id) :
                                           bke::node_tree_from_id(&id);
  bool valid = true;
  auto check = [&](const void *pointer) {
    const auto *ref = static_cast<const ID *>(pointer);
    if (ref && (!index.a.matches(*ref) || !index.b.matches(*ref) ||
                (previous && !previous->matches(*ref))))
    {
      valid = false;
      if (UndoProfile::enabled() && std::getenv("MIXAR_UNDO_TRACE_IDS")) {
        std::fprintf(stderr,
                     "UNDO_LINK %u %s -> %u %s live=%d target=%d previous=%d\n",
                     id.session_uid, id.name, ref->session_uid, ref->name,
                     int(index.a.matches(*ref)), int(index.b.matches(*ref)),
                     int(!previous || previous->matches(*ref)));
      }
    }
  };
  const bool plain = !id.asset_data && UndoTopology::plain_links(&id, check);
  if (!plain) {
    BKE_library_foreach_ID_link(
        nullptr,
        &id,
        [&](LibraryIDLinkCallbackData *data) -> int {
          /* node.cc reports the tree's owner and each node's cached
           * owner_tree. Neither is an external edge. Compare the trusted
           * slot and its value BEFORE reading a UID. A stale cache can
           * point to freed storage, or to an unrelated live tree. */
          if (tree && data->self_id == &tree->id && (data->cb_flag & IDWALK_CB_LOOPBACK) &&
              !(data->cb_flag & IDWALK_CB_OVERRIDE_LIBRARY_HIERARCHY_ROOT))
          {
            const ID *expected = data->id_pointer == &tree->owner_id ? &id : &tree->id;
            const ID *ref = *data->id_pointer;
            valid = !ref || ref == expected;
            if (!valid && reason) {
              *reason = data->id_pointer == &tree->owner_id ? "tree owner" : "node owner cache";
            }
            return valid ? IDWALK_RET_NOP : IDWALK_RET_STOP_ITER;
          }
          /* An owning embedded edge has no top-level run. Returning NOP
           * still descends into that ID (lib_query.cc), so its *external*
           * references must pass exactly the same two-index test. The
           * collection parent list is rebuilt by after_liblink, including
           * parents pointing at the Scene's embedded master collection. */
          if (!(data->cb_flag & IDWALK_CB_EMBEDDED) &&
              !(id.id_type() == ID_GR && (data->cb_flag & IDWALK_CB_LOOPBACK)))
          {
            check(*data->id_pointer);
          }
          return valid ? IDWALK_RET_NOP : IDWALK_RET_STOP_ITER;
        },
        nullptr,
        IDWALK_READONLY | IDWALK_INCLUDE_UI);
  }
  return valid;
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
  if (id.id_type() == ID_SCE || id.id_type() == ID_LI || ID_IS_LINKED(&id)) {
    return refuse("native preserve");
  }
  if (reuse.membership) {
    const auto &index = *reuse.membership;
    const bool limited = reuse.leaf_only.contains(id.session_uid);
    const bool witnessed = reuse.witnessed.contains(id.session_uid);
    const bool leaf = !ID_IS_OVERRIDE_LIBRARY_VIRTUAL(&id) &&
                      undo_tabs_relocated_leaf(id, index, witnessed || limited, selection);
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
  if (reuse.membership) {
    const auto &index = *reuse.membership;
    if (!index.a.matches(id) || !index.b.matches(id)) {
      return refuse("owner UID or address", reuse.changed.lookup_ptr(id.session_uid));
    }
    runs = {index.a.find(id.session_uid), index.b.find(id.session_uid)};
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
    if (tree_pending ||
        !undo_tabs::same_except_tags(*runs.source, *runs.target, id, type->struct_size) ||
        !undo_tabs::same_tail(runs))
    {
      if (id.override_library || ID_IS_OVERRIDE_LIBRARY_VIRTUAL(&id)) {
        return refuse("library override", &runs);
      }
      const bool proven = tree ?
                              tree_tags && undo_tabs_same_tree(
                                               runs, id, type->struct_size, *tree, *tree_tags) :
                              undo_tabs_selection_only(id, runs, selection);
      if (!proven)
      {
        return refuse("content", &runs);
      }
    }
  }
  metadata_only = reuse.try_reuse(id, g_partial.step_owners, g_partial.tab, true, true);
  return metadata_only || refuse("ownership");
}
