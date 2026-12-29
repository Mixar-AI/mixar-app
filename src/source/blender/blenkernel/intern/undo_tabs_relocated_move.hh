/* SPDX-FileCopyrightText: Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* A recreated local ID can have a new address even on a walk that
 * changes no membership. Resolve links only through the complete UID
 * indexes, with no address rebound. Never interpret opaque bytes as links. */
struct MoveComparison : RunComparison {
  bool transform = false, selection = false;
  Vector<Base *> *toggles = nullptr;
  SelectionPlan *visibility = nullptr;
  Base *active_base = nullptr;
  Vector<UndoWalkIDs::Recalc> &tags;
  ID &owner;
  struct Array {
    int count;
    const DataPairs *pairs;
  };
  Map<uint64_t, Array> arrays;

  MoveComparison(const DataPairs &ids, Vector<UndoWalkIDs::Recalc> &tags, ID &owner)
      : RunComparison(ids), tags(tags), owner(owner)
  {
  }

  bool array(int64_t slot, int count, const DataPairs &pairs)
  {
    const auto key = read_value<uint64_t>(x.data() + slot);
    if (count == 0) {
      /* A zero-length node interface has no emitted storage. */
      if (&pairs == &data) {
        memcpy(x.data() + slot, y.data() + slot, 8);
      }
      return true;
    }
    return count > 0 && key && arrays.add(key, {count, &pairs});
  }

#include "undo_tabs_move_bases.hh"
#include "undo_tabs_move_arrays.hh"
#include "undo_tabs_owned_fields.hh"

  bool prepare(const WrittenBlock &block, int64_t at, bool project = false)
  {
    const auto type = block.sdna;
    char *a = x.data() + at;
    const char *b = y.data() + at;
    auto copy = [&](size_t off, size_t size) { memcpy(a + off, b + off, size); };
    for (const DerivedField f : derived_fields(*DNA_sdna_current_get(), type)) {
      if (f.bits == 0xff) {
        copy(f.offset, f.size);
        if (f.size == sizeof(uint64_t)) {
          handled.append(f.offset);
        }
      }
      else {
        a[f.offset] = (a[f.offset] & ~f.bits) | (b[f.offset] & f.bits);
      }
    }
    if (type == dna::sdna_struct_id_get<Scene>()) {
      for (const Field &field : scene_caches) {
        copy(field.offset, field.size);
      }
    }
    if (!project && at != blocks[0].data_at && struct_is_id(type) &&
        memcmp(a + recalc_begin, b + recalc_begin, recalc_end - recalc_begin))
    {
      ID *live = nullptr;
      if (owner.id_type() == ID_SCE && type == dna::sdna_struct_id_get<Collection>()) {
        if (auto *master = reinterpret_cast<Scene *>(&owner)->master_collection) {
          live = &master->id;
        }
      }
      else if (type == dna::sdna_struct_id_get<bNodeTree>()) {
        if (auto *tree = bke::node_tree_from_id(&owner)) {
          live = &tree->id;
        }
      }
      if (!live || block.old != uint64_t(live) ||
          read_value<uint32_t>(b + offsetof(ID, session_uid)) != live->session_uid)
      {
        return false;
      }
      EvaluationTags target;
      target.read(b);
      tags.append({live, target.target_recalc, target.target_tags});
      copy(recalc_begin, recalc_end - recalc_begin);
    }
    if (type == dna::sdna_struct_id_get<Editing>()) {
      copy(offsetof(Editing, runtime), sizeof(Editing::runtime));
    }
    if (type == dna::sdna_struct_id_get<ToolSettings>()) {
      using Particle = decltype(ToolSettings::particle);
      for (size_t off : {offsetof(Particle, scene),
                         offsetof(Particle, object),
                         offsetof(Particle, paintcursor)})
      {
        copy(offsetof(ToolSettings, particle) + off, 8);
      }
    }
    if (!project && type == dna::sdna_struct_id_get<Object>()) {
      if (at != blocks[0].data_at || owner.id_type() != ID_OB) {
        return false;
      }
      for (size_t off : {offsetof(Object, flag), offsetof(Object, base_flag)}) {
        if (memcmp(a + off, b + off, 2)) {
          if (!selection_delta(a,
                               b,
                               off,
                               off == offsetof(Object, flag) ? short(OB_SELECT) :
                                                               short(BASE_SELECTED)))
          {
            return false;
          }
          selection = true;
          copy(off, 2);
        }
      }
      for (Field field : channels) {
        if (memcmp(a + field.offset, b + field.offset, field.size)) {
          transform = true;
          copy(field.offset, field.size);
        }
      }
    }
    /* A changed active key needs its own live list proof in prove_selection.
     * Translate the saved key to the same allocation in the live stream. */
    if (project && type == dna::sdna_struct_id_get<ViewLayer>()) {
      constexpr int off = offsetof(ViewLayer, basact);
      const uint64_t key = read_value<uint64_t>(a + off);
      if (key) {
        const auto *mapped = data.keys.lookup_ptr(key);
        if (!mapped) {
          return false;
        }
        memcpy(a + off, mapped, 8);
      }
      handled.append(off);
    }
    if (toggles && type == dna::sdna_struct_id_get<ViewLayer>() && !active(block, a, b)) {
      return false;
    }
    if (!base_flags(block, a, b)) {
      return false;
    }
    if (owner.id_type() == ID_AC && !action_arrays(type, at)) {
      return false;
    }
    if (type == dna::sdna_struct_id_get<Object>() && read_value<uint64_t>(a + offsetof(Object, mat)) &&
        !array(at + offsetof(Object, mat),
               read_value<decltype(Object::totcol)>(a + offsetof(Object, totcol)), ids))
    {
      return false;
    }
    if (type == dna::sdna_struct_id_get<Mesh>()) {
      const auto flag = offsetof(Mesh, texspace_flag);
      if ((a[flag] & b[flag] & ME_TEXSPACE_FLAG_AUTO) != 0) {
        a[flag] ^= (a[flag] ^ b[flag]) & ME_TEXSPACE_FLAG_AUTO_EVALUATED;
      }
      if (read_value<uint64_t>(a + offsetof(Mesh, mat)) &&
          !array(at + offsetof(Mesh, mat),
                 read_value<decltype(Mesh::totcol)>(a + offsetof(Mesh, totcol)),
                 ids))
      {
        return false;
      }
    }
    if (!owned_fields(type, at)) {
      return false;
    }
    if (type == dna::sdna_struct_id_get<bNodeTree>() ||
        type == dna::sdna_struct_id_get<bNodeTreeInterfacePanel>())
    {
      const int64_t panel = type == dna::sdna_struct_id_get<bNodeTree>() ?
                                at + offsetof(bNodeTree, tree_interface) +
                                    offsetof(bNodeTreeInterface, root_panel) :
                                at;
      const int count = read_value<int>(x.data() + panel + offsetof(bNodeTreeInterfacePanel, items_num));
      if (count != read_value<int>(y.data() + panel + offsetof(bNodeTreeInterfacePanel, items_num)) ||
          !array(panel + offsetof(bNodeTreeInterfacePanel, items_array), count, data))
      {
        return false;
      }
    }
    for (const int off : pointer_offsets(type, true)) {
      if (handled_slot(off)) {
        continue;
      }
      const uint64_t key = read_value<uint64_t>(a + off);
      if (!pointer(at + off, embedded.contains(key) ? data : ids)) {
        return false;
      }
    }
    return true;
  }

  Set<uint64_t> embedded;

  bool matches(const UndoTabReuse::Runs &runs,
               int h,
               size_t scene_ids = 0,
               const MemFile *target = nullptr)
  {
    if (!load(runs, h, scene_ids, target) || !struct_is_id(blocks[0].sdna)) {
      return false;
    }
    for (const auto &block : blocks) {
      if (block.data_at != h && struct_is_id(block.sdna)) {
        embedded.add(block.old);
      }
    }
    return compare([&](const WrittenBlock &block, int64_t at) { return prepare(block, at); },
                   [&]() { return compare_arrays(); });
  }

  void report_refusal() const
  {
    const char *profile = std::getenv("MIXAR_UNDO_PROFILE");
    if (!profile || !STREQ(profile, "1")) {
      return;
    }
    std::string reason = "block layout or array";
    for (const WrittenBlock &p : blocks) {
      const int64_t stride = p.len / p.nr;
      for (int64_t i = 0; i < p.len; i++) {
        const int64_t at = p.data_at + i;
        if (failed >= 0 ? failed == at : x[at] != y[at]) {
          reason = field_name(p.sdna, stride ? i % stride : i);
          std::fprintf(stderr, "UNDO_PROFILE move_declined type=%.2s field=%s\n",
                       owner.name, reason.c_str());
          return;
        }
      }
    }
    std::fprintf(stderr, "UNDO_PROFILE move_declined type=%.2s field=%s\n",
                 owner.name, reason.c_str());
  }
};

/* A property patch can change the lengths of the two Scene runs. Compare
 * the remaining blocks only after the property and render plans validated
 * their own slices. Discard any partial selection plan on success. */
inline bool same_scene_data(Scene &scene,
                            const UndoTabReuse::Runs &runs,
                            int h,
                            SelectionPlan &plan,
                            size_t scene_ids)
{
  DataPairs ids;
  Vector<UndoWalkIDs::Recalc> tags;
  MoveComparison check(ids, tags, scene.id);
  /* Refreshing a brush can relocate string DATA alongside a visibility
   * edit. Require paired allocations and the same live Base proof. */
  SelectionPlan pending;
  check.visibility = &pending;
  if (!check.matches(runs, h, scene_ids) || check.transform || check.selection) {
    check.report_refusal();
    return false;
  }
  if (!tags.is_empty()) {
    if (tags.size() != 1 || !scene.master_collection || tags[0].id != &scene.master_collection->id) {
      return false;
    }
    pending.tag_master = true;
    pending.master = {tags[0].up_to, tags[0].recalc};
  }
  plan = std::move(pending);
  plan.read(runs.target->buf + h);
  return true;
}

/* scene_undo_preserve retains live tool settings, even when the saved
 * destination predates Sculpt. Require the entire input Scene from this
 * exact source step and the output of a successful read to this exact
 * destination. Revalidate links and allocation pairs in both comparisons.
 * The first walk always takes the reader. */
static bool same_brush_input(UndoTabReuse &reuse, ID &id, const UndoTabReuse::Runs &runs, int h)
{
  Cursor previous, live, target;
  const size_t capacity = reuse.walk.entries.size() * 2;
  if (reuse.membership || reuse.dictionary->pages || reuse.from->pages || reuse.to->pages ||
      !previous.build(reuse.dictionary->chunks.first(), capacity) ||
      !live.build(reuse.from->chunks.first(), capacity) ||
      !target.build(reuse.to->chunks.first(), capacity) || !previous.compatible(live, true) ||
      !previous.compatible(target, true) || !previous.matches(id))
  {
    return false;
  }
  DataPairs ids;
  Vector<UndoWalkIDs::Recalc> tags;
  MoveComparison source(ids, tags, id);
  return source.matches({runs.source, previous.find(id.session_uid)}, h, reuse.walk.entries.size());
}

static bool relocated_move(UndoTabReuse &reuse, uint32_t tab)
{
  /* Only an Object can supply a transform. With a complete sparse delta
   * we can leave a relocated brush and its Scene to the value planner
   * without first pairing every Base for an impossible move. */
  const auto &delta = reuse.walk.delta;
  if (!delta.empty() && std::none_of(delta.begin(), delta.end(), [](const auto &entry) {
        return entry.id->id_type() == ID_OB;
      }))
  {
    return false;
  }
  if (reuse.changed.is_empty() ||
      (!reuse.membership && !reuse.move_only && reuse.changed.size() == 1) ||
      reuse.live_map->single_scene != tab || g_partial.step_owners->single_scene != tab ||
      reuse.source_map->single_scene != tab || (reuse.membership && reuse.membership->rebound))
  {
    return false;
  }
  DataPairs ids;
  if (reuse.membership) {
    const auto &index = *reuse.membership;
    /* partial_validate interns an equal target as the live partition.
     * A move can neither create nor remove an owned ID. */
    if (reuse.live_map != g_partial.step_owners) {
      return false;
    }
    bool movement = false;
    for (const auto [uid, id] : reuse.walk.entries) {
      if (BKE_undo_owner_map_lookup(reuse.live_map, uid) != tab) {
        continue;
      }
      const auto *target = index.b.find(uid);
      if (!index.a.matches(*id) || !target) {
        return false;
      }
      /* A successful move requires at least one changed channel. Check
       * before pairing the Scene's bases, even for a reordered population. */
      if (!movement && id->id_type() == ID_OB && reuse.changed.contains(uid)) {
        const char *a = id_start(*index.a.find(uid), *id, sizeof(Object));
        const char *b = id_start(*target, *id, sizeof(Object), Cursor::address(target));
        if (!a || !b) {
          return false;
        }
        for (const Field field : channels) {
          if (memcmp(a + field.offset, b + field.offset, field.size)) {
            movement = true;
            break;
          }
        }
      }
      if (!index.b.matches(*id)) {
        const auto *info = BKE_idtype_get_info_from_idcode(id->id_type());
        if (!info || !reuse.changed.contains(uid) ||
            !ids.add(uint64_t(id), Cursor::address(target), info->struct_size))
        {
          return false;
        }
      }
    }
    if (!movement || ids.keys.is_empty()) {
      return false;
    }
  }
  else if (reuse.aligned && delta.empty()) {
    /* Do not build a private allocation map for a structural change
     * that cannot satisfy the required nonempty transform set. */
    bool movement = false;
    for (const auto &runs : reuse.changed.values()) {
      const auto *a = runs.source, *b = runs.target;
      if (!a || !b || a->size < 32 || b->size < 32)
        return false;
      if (read_value<int>(a->buf) != ID_OB)
        continue;
      const size_t h = read_value<uint64_t>(a->buf + 16) == sizeof(Object) ? 32 : 24;
      if (a->size < h + sizeof(Object) || b->size < h + sizeof(Object))
        return false;
      for (const Field field : channels) {
        const size_t off = h + field.offset;
        if (memcmp(a->buf + off, b->buf + off, field.size)) {
          movement = true;
          break;
        }
      }
      if (movement)
        break;
    }
    if (!movement)
      return false;
  }
  bool observe = false;
  Set<uint32_t> moves;
  int64_t verified = 0;
  for (const auto [uid, id] : reuse.walk.candidates()) {
    const auto *runs = reuse.changed.lookup_ptr(uid);
    if (!runs || BKE_undo_owner_map_lookup(reuse.live_map, uid) != tab) {
      continue;
    }
    ++verified;
    const auto *info = BKE_idtype_get_info_from_idcode(id->id_type());
    if (!info || id->session_uid != uid || ID_IS_LINKED(id) || id->override_library ||
        ID_IS_OVERRIDE_LIBRARY_VIRTUAL(id) ||
        BKE_undo_owner_map_lookup(g_partial.step_owners, uid) != tab)
    {
      return false;
    }
    const auto &a = *runs->source, &b = *runs->target;
    const char *x = id_start(a, *id, info->struct_size);
    const char *y = b.size >= 16 ? id_start(b, *id, info->struct_size, Cursor::address(&b)) :
                                   nullptr;
    if (!x || !y || x - a.buf != y - b.buf) {
      return false;
    }
    switch (id->id_type()) {
      case ID_SCE:
      case ID_GR:
      case ID_OB:
      case ID_ME:
      case ID_CA:
      case ID_LS:
      case ID_PA:
      case ID_WO:
      case ID_LA:
      case ID_MA:
      case ID_AC:
      case ID_IM:
      case ID_NT:
        break;
      default:
        if (!same_except_tags(a, b, *id, info->struct_size) || !same_tail(*runs)) {
          return false;
        }
        continue;
    }
    MoveComparison check(ids, reuse.embedded_tags, *id);
    auto pair = *runs;
    if (uid == tab) {
      if (reuse.brush) {
        if (!same_brush_input(reuse, *id, pair, int(x - a.buf))) {
          return false;
        }
        const auto &record = bindings.preserve;
        if (!record.scene || record.from != reuse.source_serial ||
            record.to != reuse.target_serial)
        {
          observe = true;
          continue;
        }
        pair.target = record.scene->chunks.first();
        if (!pair.target || !id_start(*pair.target, *id, sizeof(Scene))) {
          return false;
        }
      }
      check.toggles = &reuse.toggles;
    }
    const MemFile *target = (id->id_type() == ID_ME || id->id_type() == ID_IM) ? reuse.to : nullptr;
    if (!check.matches(
            pair, int(x - a.buf), uid == tab ? reuse.walk.entries.size() : 0, target))
    {
      check.report_refusal();
      return false;
    }
    if (id->id_type() == ID_IM && !check.image_source(*reuse.to, y)) {
      check.report_refusal();
      return false;
    }
    if (check.active_base) {
      reuse.active_base = check.active_base;
    }
    if (check.selection) {
      reuse.selected.add(uid);
    }
    if (check.transform) {
      moves.add(uid);
    }
  }
  if (reuse.brush && !reuse.changed.contains(tab)) {
    return false;
  }
  if (moves.is_empty() || verified != reuse.changed.size()) {
    return false;
  }
  if (observe) {
    reuse.observe = true;
    return false;
  }
  reuse.transforms = std::move(moves);
  return true;
}
