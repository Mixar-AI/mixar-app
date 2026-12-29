/* SPDX-FileCopyrightText: Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

  /* A first brush visit can also switch the active object. Resolve the
   * saved Base through its paired block and the synchronized live list. */
  bool active(const WrittenBlock &block, char *a, const char *b)
  {
    constexpr size_t off = offsetof(ViewLayer, basact);
    const auto before = read_value<uint64_t>(a + off), after = read_value<uint64_t>(b + off);
    if (data.matches(before, after)) {
      return true;
    }
    if (active_base || !after || owner.id_type() != ID_SCE || block.nr != 1) {
      return false;
    }
    auto &layers = reinterpret_cast<Scene *>(&owner)->view_layers;
    ViewLayer *layer = layers.first();
    if (!layers.is_single() || uint64_t(layer) != block.old || !BKE_view_layer_is_synced(*layer) ||
        before != uint64_t(layer->basact))
    {
      return false;
    }
    int64_t i = &block - blocks.data();
    for (Base &base : BKE_view_layer_object_bases_get(layer)->items_mutable()) {
      if (++i >= blocks.size()) {
        return false;
      }
      const WrittenBlock &p = blocks[i];
      if (p.sdna != dna::sdna_struct_id_get<Base>() || p.nr != 1 || p.len != sizeof(Base) ||
          p.old != uint64_t(&base))
      {
        return false;
      }
      if (data.matches(p.old, after)) {
        if (read_value<uint64_t>(x.data() + p.data_at + offsetof(Base, object)) !=
            uint64_t(base.object))
        {
          return false;
        }
        active_base = &base;
        memcpy(a + off, &p.old, 8);
        return true;
      }
    }
    return false;
  }

  bool base_flags(const WrittenBlock &block, char *a, const char *b)
  {
    if ((toggles || visibility) && block.sdna == dna::sdna_struct_id_get<Base>() &&
        memcmp(a + offsetof(Base, flag), b + offsetof(Base, flag), 2))
    {
      if (owner.id_type() != ID_SCE || block.nr != 1 ||
          !selection_delta(a, b, offsetof(Base, flag),
                           visibility ? restriction_flags | BASE_HIDDEN | BASE_SELECTED :
                                        BASE_SELECTED))
      {
        return false;
      }
      Base *found = nullptr;
      auto &scene = *reinterpret_cast<Scene *>(&owner);
      if (!scene.view_layers.is_single() || !BKE_view_layer_is_synced(*scene.view_layers.first()))
      {
        return false;
      }
      for (Base &base :
           BKE_view_layer_object_bases_get(scene.view_layers.first())->items_mutable())
      {
        if (uint64_t(&base) == block.old &&
            uint64_t(base.object) == read_value<uint64_t>(a + offsetof(Base, object)) &&
            short(base.flag) == read_value<short>(a + offsetof(Base, flag)))
        {
          found = &base;
          break;
        }
      }
      if (!found) {
        return false;
      }
      if (visibility) {
        const short flags = read_value<short>(b + offsetof(Base, flag));
        if (!visibility->restrictions.is_empty() || (short(found->flag) ^ flags) == BASE_SELECTED) {
          return false;
        }
        visibility->restrictions.append({found, flags});
      }
      else if (!toggles->is_empty()) {
        return false;
      }
      else {
        toggles->append(found);
      }
      memcpy(a + offsetof(Base, flag), b + offsetof(Base, flag), 2);
    }
    return true;
  }
