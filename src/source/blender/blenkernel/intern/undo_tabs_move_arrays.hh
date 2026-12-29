/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Included in MoveComparison. A pointer array is raw DATA. Only decode arrays
 * named by the matching typed owner and require the declared number of keys. */
bool action_arrays(int type, int64_t at)
{
  auto slots = [&](int offset, int length) {
    const int n = read_value<int>(x.data() + at + length);
    return n == 0 ? true : array(at + offset, n, data);
  };
#define ACTION_SLOTS(T, member) slots(offsetof(T, member), offsetof(T, member##_num))
  if (type == dna::sdna_struct_id_get<bAction>()) {
    return ACTION_SLOTS(bAction, layer_array) && ACTION_SLOTS(bAction, slot_array) &&
           ACTION_SLOTS(bAction, strip_keyframe_data_array);
  }
  if (type == dna::sdna_struct_id_get<ActionLayer>()) {
    return ACTION_SLOTS(ActionLayer, strip_array);
  }
  if (type == dna::sdna_struct_id_get<ActionStripKeyframeData>()) {
    return ACTION_SLOTS(ActionStripKeyframeData, channelbag_array);
  }
  if (type == dna::sdna_struct_id_get<ActionChannelbag>()) {
    return ACTION_SLOTS(ActionChannelbag, group_array) &&
           ACTION_SLOTS(ActionChannelbag, fcurve_array);
  }
#undef ACTION_SLOTS
  return true;
}

/* Image wrappers can move, but the packed payload is outside the stream.
 * Require the same immutable allocation and byte count in the destination.
 * A reload can invalidate cached pixels even without a change to DNA. */
bool image_source(const MemFile &target, const char *saved) const
{
  EvaluationTags tags;
  tags.read(saved);
  if ((owner.recalc | owner.recalc_after_undo_push | owner.recalc_up_to_undo_push |
       tags.target_tags | tags.target_recalc) & ID_RECALC_SOURCE)
  {
    return false;
  }
  for (const WrittenBlock &block : blocks) {
    if (block.sdna == dna::sdna_struct_id_get<PackedFile>()) {
      if (block.nr != 1 || block.len != sizeof(PackedFile)) {
        return false;
      }
      const auto file = read_value<PackedFile>(x.data() + block.data_at);
      if (!library_pin(file, target)) {
        return false;
      }
    }
  }
  return true;
}

bool compare_arrays()
{
  for (const auto &block : blocks) {
    const Array *array = arrays.lookup_ptr(block.old);
    if (!array) {
      /* Unknown raw arrays compare byte for byte. A recycled key
       * could change the meaning of an unchanged pointer slot. */
      if (!block.sdna && (!data.moved.is_empty() || !ids.moved.is_empty())) {
        for (int64_t i = 0; i + 8 <= block.len; i += 8) {
          const auto key = read_value<uint64_t>(x.data() + block.data_at + i);
          if (data.rebound(key) || ids.rebound(key)) {
            return false;
          }
        }
      }
      continue;
    }
    if (block.sdna || block.nr != 1 || block.len != int64_t(array->count) * 8) {
      return false;
    }
    for (int i = 0; i < array->count; ++i) {
      const int64_t slot = block.data_at + int64_t(i) * 8;
      if ((array->pairs == &data &&
           !data.keys.contains(read_value<uint64_t>(x.data() + slot))) ||
          !pointer(slot, *array->pairs))
      {
        return false;
      }
    }
    arrays.remove(block.old);
  }
  return arrays.is_empty();
}
