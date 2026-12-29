/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

namespace undo_batch {

struct StructuralPolicy {
  static constexpr bool shape_keys = true;
  static constexpr bool multiple_layers = true;

  static bool standalone_tree(int code) { return code == ID_NT; }

  static bool extra_type(int code)
  {
    return ELEM(code, ID_CA, ID_LA, ID_WO, ID_CU_LEGACY, ID_KE, ID_AC, ID_NT, ID_TE);
  }

  static bool extra_object(int kind)
  {
    return ELEM(kind, OB_CAMERA, OB_LAMP, OB_CURVES_LEGACY, OB_SURF, OB_FONT,
                OB_ARMATURE, OB_LIGHTPROBE, OB_SPEAKER, OB_CURVES, OB_POINTCLOUD);
  }

  static int metadata(const ID &id, int flags)
  {
    return BKE_undo_tabs_retained_recalc(id, flags);
  }

  /* Match read_libblock_undo_restore_identical for exact live runs.
   * Only metadata or content changes replay directional recalc. */
  static int identical(const ID &id, int)
  {
    return id.recalc | direct_link_id_restore_recalc_exceptions(&id);
  }

  static bool disposable(const void *slot)
  {
    return BKE_undo_tabs_disposable_base(slot);
  }

  static void detach(Main &main)
  {
    BKE_undo_tabs_detach_removed_bases(main, true);
  }

  static void sync(Main &main)
  {
    BKE_undo_tabs_sync_shared_layers(main);
  }

  /* set_background writes Object.base_flag once per layer. The last
   * layer need not be the displayed one. Restore the displayed Base as
   * the writeback source without changing selection in any layer. */
  static void sync_displayed_layer(Scene &scene)
  {
    ViewLayer *layer = BKE_undo_tabs_batch_layer();
    if (layer && scene.view_layers.last() != layer) {
      for (Base &base : *BKE_view_layer_object_bases_get(layer)) {
        BKE_scene_object_base_flag_sync_from_base(&base);
      }
    }
  }

  /* Before lib-link, decoded ID fields are file keys. Never follow them.
   * A changed binding must be complete in both populations. An unchanged
   * reciprocal binding can instead end at a retained, resolved partner. */
  struct Pairs {
    Map<const void *, const void *> keys, owners;

    bool add(const void *token, ID *id)
    {
      switch (id->id_type()) {
        case ID_KE: {
          const ID *from = id_cast<Key *>(id)->from;
          return from && keys.add(token, from);
        }
        case ID_ME:
        case ID_CU_LEGACY: {
          const Key *key = id->id_type() == ID_ME ? id_cast<Mesh *>(id)->key :
                                                     id_cast<Curve *>(id)->key;
          return !key || owners.add(key, token);
        }
        default:
          return true;
      }
    }
  };

  static ID *partner(ID *id)
  {
    switch (id->id_type()) {
      case ID_KE:
        return id_cast<Key *>(id)->from;
      case ID_ME:
        return reinterpret_cast<ID *>(id_cast<Mesh *>(id)->key);
      case ID_CU_LEGACY:
        return reinterpret_cast<ID *>(id_cast<Curve *>(id)->key);
      default:
        return nullptr;
    }
  }

  static bool paired(const Vector<Change> &changes, const Vector<ID *> &removed,
                     FileData *fd = nullptr)
  {
    Set<ID *> touched;
    bool keyed = false;
    for (const Change &item : changes)
      keyed |= item.original && partner(item.original);
    if (fd && keyed) {
      for (const Change &item : changes)
        if (item.original)
          touched.add(item.original);
      for (ID *id : removed)
        touched.add(id);
    }
    int retained = 0;
    Pairs outgoing, incoming;
    for (ID *id : removed) {
      if (!outgoing.add(id, id)) {
        return false;
      }
    }
    for (const Change &item : changes) {
      ID *live = item.original;
      ID *other = live ? partner(live) : nullptr;
      if (fd && other && !touched.contains(other)) {
        ID *token = partner(item.decoded);
        if (!token || newlibadr(fd, item.decoded, false, token) != other ||
            live->id_type() != item.decoded->id_type() || partner(other) != live ||
            (live->id_type() == ID_KE) == (other->id_type() == ID_KE))
        {
          return decline("retained key binding", live->session_uid);
        }
        ++retained;
        continue;
      }
      if ((item.original && !outgoing.add(item.original, item.original)) ||
          !incoming.add(item.key, item.decoded))
      {
        return false;
      }
    }
    if (outgoing.owners != outgoing.keys || incoming.owners != incoming.keys)
      return false;
    if (retained && UndoProfile::enabled())
      std::fprintf(stderr, "UNDO_PROFILE retained_key_pairs=%d\n", retained);
    return true;
  }
};

}  // namespace undo_batch

bool BLO_undo_read_batch(Main &main, MemFile &file, int direction, FunctionRef<void()> setup)
{
  /* Only a synchronized active layer with no live mode session can
   * authorize structural replacements across retained tabs. */
  if (BKE_undo_tabs_batch_layer()) {
    return BLO_undo_read_batch<undo_batch::StructuralPolicy>(main, file, direction, setup);
  }
  return BLO_undo_read_batch<undo_batch::SessionPolicy>(main, file, direction, setup);
}
