/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

namespace blender {

/* -------------------------------------------------------------------- */
/** \name Harness view
 * \{ */

/* BLI's size_in_bytes includes slots already inside the struct. */
template<typename K, typename V, int64_t N> static size_t undo_table_bytes(const Map<K, V, N> &table)
{
  constexpr int64_t slots = LoadFactor::compute_total_slots(N, 1, 2);
  return table.capacity() > slots ? size_t(table.size_in_bytes()) : 0;
}

template<typename K, int64_t N> static size_t undo_table_bytes(const Set<K, N> &table)
{
  constexpr int64_t slots = LoadFactor::compute_total_slots(N, 1, 2);
  return table.capacity() > slots ? size_t(table.size_in_bytes()) : 0;
}

size_t BKE_undo_step_tab_memory(const UndoStep *us, Set<const UndoOwnerMap *> &counted)
{
  size_t bytes = us->type->step_size;
  if (const auto *cursors = static_cast<const Map<uint32_t, UndoStep *> *>(us->mixar_cursors)) {
    bytes += sizeof(*cursors) + undo_table_bytes(*cursors);
  }
  if (const auto *walk = static_cast<const WalkRestored *>(us->mixar_walk_restored)) {
    bytes += sizeof(*walk) + undo_table_bytes(walk->ids) + undo_table_bytes(walk->in_edit) +
             undo_table_bytes(walk->modes) + undo_table_bytes(walk->authors) + walk->name_bytes;
  }
  const UndoOwnerMap *map = us->mixar_owners;
  if (map && counted.add(map)) {
    bytes += sizeof(*map) + undo_table_bytes(map->owner) + undo_table_bytes(map->shared_by) +
             undo_table_bytes(map->orphan_claims) + undo_table_bytes(map->shared_name) +
             undo_table_bytes(map->shared_type) + undo_vector_bytes(map->shared_names) +
             map->nested_bytes;
  }
  return bytes;
}

static void json_escape_into(std::string &out, const char *text)
{
  for (const char *p = text; p != nullptr && *p; p++) {
    switch (*p) {
      case '"':
        out += "\\\"";
        break;
      case '\\':
        out += "\\\\";
        break;
      case '\n':
        out += "\\n";
        break;
      default:
        if (uint8_t(*p) < 0x20) {
          out += ' ';
        }
        else {
          out += *p;
        }
    }
  }
}

std::string BKE_undo_tabs_history_json(const wmWindowManager *wm)
{
  std::string out = "{";
  const UndoStack *ustack = (wm != nullptr && wm->runtime != nullptr) ? wm->runtime->undo_stack :
                                                                       nullptr;
  uint32_t current = UNDO_TAB_DOCUMENT;
  if (wm != nullptr) {
    const wmWindow *win = (wm->runtime != nullptr && wm->runtime->winactive != nullptr) ?
                              wm->runtime->winactive :
                              wm->windows.first_as<const wmWindow>();
    if (win != nullptr && win->scene != nullptr) {
      current = BKE_undo_tab_uid_for_scene(G_MAIN, win->scene);
    }
  }
  out += "\"enabled\":" + std::string(BKE_undo_tabs_enabled() ? "true" : "false");
  out += ",\"current_tab\":" + std::to_string(current);
  out += ",\"steps\":[";
  if (ustack != nullptr) {
    const UndoStep *cursor = (current != UNDO_TAB_DOCUMENT) ?
                                 BKE_undosys_tab_cursor(const_cast<UndoStack *>(ustack), current) :
                                 nullptr;
    int index = BLI_listbase_count(&ustack->steps) - 1;
    Set<const UndoOwnerMap *> counted;
    bool first = true;
    for (const UndoStep *us = ustack->steps.last_as<const UndoStep>(); us; us = us->prev) {
      if (!first) {
        out += ",";
      }
      first = false;
      out += "{\"index\":" + std::to_string(index--);
      out += ",\"name\":\"";
      json_escape_into(out, us->name);
      out += "\",\"type\":\"";
      json_escape_into(out, us->type != nullptr ? us->type->identifier : "");
      out += "\",\"tab_uid\":" + std::to_string(us->mixar_tab_uid);
      out += ",\"author_uid\":" + std::to_string(us->mixar_author_uid);
      out += ",\"skip\":" + std::string(us->skip ? "true" : "false");
      out += ",\"active\":" + std::string(us == ustack->step_active ? "true" : "false");
      out += ",\"applied\":" + std::string(us->is_applied ? "true" : "false");
      out += ",\"cursor\":" + std::string(us == cursor ? "true" : "false");
      out += ",\"memfile\":" +
             std::string((us->type != nullptr && STREQ(us->type->identifier, "GLOBAL_UNDO")) ? "true" :
                                                                                         "false");
      out += ",\"owners\":" + std::to_string(BKE_undo_owner_map_size(us->mixar_owners));
      out += ",\"shared\":" + std::to_string(BKE_undo_owner_map_shared_count(us->mixar_owners));
      out += ",\"shared_names\":[";
      if (us->mixar_owners != nullptr) {
        bool first_name = true;
        for (const std::string &name : us->mixar_owners->shared_names) {
          if (!first_name) {
            out += ",";
          }
          first_name = false;
          out += "\"";
          json_escape_into(out, name.c_str());
          out += "\"";
        }
      }
      out += "],\"owner_map_ms\":" +
             std::to_string(us->mixar_owner_ms);
      const size_t tab_bytes = BKE_undo_step_tab_memory(us, counted);
      out += ",\"tab_bytes\":" + std::to_string(tab_bytes);
      out += ",\"step_bytes\":" + std::to_string(us->data_size + tab_bytes);
      out += ",\"owner_reused\":" + std::string(us->mixar_owner_hit ? "true" : "false");
      out += ",\"translation_in_place\":" + std::string(us->mixar_last_translation ? "true" : "false");
      out += ",\"declined\":\"";
      json_escape_into(out, us->mixar_declined);
      out += "\"";
      out += ",\"last_reused\":" + std::to_string(us->mixar_last_reused);
      out += ",\"last_reread\":" + std::to_string(us->mixar_last_reread);
      out += ",\"live_batch\":" + std::string(us->mixar_live_batch ? "true" : "false");
      out += ",\"read_types\":{";
      for (int i = 0; i < us->mixar_read_type_count; ++i) {
        const auto &entry = us->mixar_read_types[i];
        out += i ? ",\"" : "\"";
        out.append(reinterpret_cast<const char *>(&entry.code), 2);
        out += "\":" + std::to_string(entry.count);
      }
      out += "}";
      out += "}";
    }
  }
  out += "]}";
  return out;
}

/** \} */

}  // namespace blender
