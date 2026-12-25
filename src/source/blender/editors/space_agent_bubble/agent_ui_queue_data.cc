/* SPDX-FileCopyrightText: 2026 Mixar Authors
 * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

#include "BLI_string.hh"
#include "BLI_utildefines.hh"
#include "BLT_translation.hh"
#include "DNA_windowmanager_types.h"
#include "MEM_guardedalloc.h"
#include "ED_mixie_rna.hh"
#include "RNA_access.hh"
#include "agent_ui_queue_intern.hh"

namespace blender::agent_queue {

bool state_is(const char *state, const char *name)
{
  return STREQ(state, name);
}

/** C++ mirror of the UIList's `_status_word` — one vocabulary, two surfaces.
 * A failed job says why in two words (\a headline, from failure_info.py).
 * Translated here, per gather (Python's substate text is drawn as written). */
void status_word(const char *state, const char *substate, const char *headline, char r_out[64])
{
  const char *word = "";
  if (state_is(state, "SUCCESS")) {
    word = IFACE_("Done");
  }
  else if (state_is(state, "FAILED")) {
    word = (headline && headline[0]) ? IFACE_(headline) : IFACE_("Failed");
  }
  else if (state_is(state, "CANCELLED")) {
    word = IFACE_("Cancelled");
  }
  else if (state_is(state, "PAUSED_AUTH")) {
    word = IFACE_("Waiting for sign-in");
  }
  else if (state_is(state, "RUNNING_SUBMIT") || state_is(state, "RUNNING_POLL") ||
           state_is(state, "RUNNING_DOWNLOAD"))
  {
    word = (substate && substate[0]) ? substate : IFACE_("Processing");
  }
  else if (state_is(state, "PENDING")) {
    word = (substate && substate[0]) ? substate : IFACE_("Queued");
  }
  else {
    word = (substate && substate[0]) ? substate : "";
  }
  BLI_strncpy(r_out, word, 64);
}

void read_item_string(PointerRNA *item, const char *name, char *r_buf, const int buf_len)
{
  r_buf[0] = '\0';
  PropertyRNA *prop = RNA_struct_find_property(item, name);
  if (!prop || RNA_property_type(prop) != PROP_STRING) {
    return;
  }
  /* Never the bare RNA_property_string_get — it is strcpy-shaped and a value
   * longer than the buffer overflows it. The alloc form clamps to the fixed
   * buffer and only heap-allocates past it. */
  int len = 0;
  char *value = RNA_property_string_get_alloc(item, prop, r_buf, buf_len, &len);
  if (value != r_buf) {
    BLI_strncpy(r_buf, value, size_t(buf_len));
    MEM_delete(value);
  }
  r_buf[buf_len - 1] = '\0';
}

/** Whole unix seconds. The epoch is an IntProperty because a float32 cannot
 * hold one: its ULP at 1.79e9 is 128 s, which had the elapsed clock reading up
 * to a minute wrong and ticking in ~2-minute jumps. */
int read_item_int(PointerRNA *item, const char *name)
{
  PropertyRNA *prop = RNA_struct_find_property(item, name);
  if (!prop || RNA_property_type(prop) != PROP_INT) {
    return 0;
  }
  return RNA_property_int_get(item, prop);
}

/** Unbounded string read — failure reasons run to hundreds of characters. */
static std::string read_item_std_string(PointerRNA *item, const char *name)
{
  PropertyRNA *prop = RNA_struct_find_property(item, name);
  return prop && RNA_property_type(prop) == PROP_STRING ? RNA_property_string_get(item, prop) :
                                                         std::string();
}

static void read_failure(PointerRNA *item, QueueFailure &r_failure)
{
  read_item_string(item, "job_id", r_failure.job_id, sizeof(r_failure.job_id));
  read_item_string(item, "feature_key", r_failure.feature_key, sizeof(r_failure.feature_key));
  read_item_string(item, "error_headline", r_failure.headline, sizeof(r_failure.headline));
  r_failure.message = read_item_std_string(item, "error_message");
  if (r_failure.message.empty()) {
    r_failure.message = read_item_std_string(item, "user_message");
  }
  if (r_failure.message.empty()) {
    r_failure.message = "Generation failed";
  }
  r_failure.reason = read_item_std_string(item, "error_reason");
  r_failure.hint = read_item_std_string(item, "error_hint");
  r_failure.details = read_item_std_string(item, "error_details");
  if (r_failure.details.empty()) {
    r_failure.details = r_failure.message;
  }
}

float read_item_float(PointerRNA *item, const char *name)
{
  PropertyRNA *prop = RNA_struct_find_property(item, name);
  if (!prop || RNA_property_type(prop) != PROP_FLOAT) {
    return 0.0f;
  }
  return RNA_property_float_get(item, prop);
}

/** m:ss, or h:mm:ss past the hour — mirrors labels.py format_elapsed. */
void format_elapsed(double seconds, char r_out[32])
{
  if (seconds < 0.0) {
    seconds = 0.0;
  }
  const int total = int(seconds);
  const int m = total / 60;
  const int sec = total % 60;
  /* Parameter arrays decay to pointers, so SNPRINTF's ARRAY_SIZE can't see
   * the bound — pass it explicitly. */
  if (m >= 60) {
    BLI_snprintf(r_out, 32, "%d:%02d:%02d", m / 60, m % 60, sec);
  }
  else {
    BLI_snprintf(r_out, 32, "%d:%02d", m, sec);
  }
}

static bool queue_items(wmWindowManager *wm, PointerRNA &queue, PropertyRNA *&items)
{
  if (!mixie_rna::current(wm)) {
    return false;
  }
  PointerRNA wm_ptr = RNA_id_pointer_create(&wm->id);
  PropertyRNA *prop = mixie_rna::property(&wm_ptr, "mixie_queue", PROP_POINTER);
  if (!prop) {
    return false;
  }
  queue = RNA_property_pointer_get(&wm_ptr, prop);
  items = mixie_rna::property(&queue, "items", PROP_COLLECTION);
  return items != nullptr;
}

int total_rows(wmWindowManager *wm)
{
  PointerRNA queue;
  PropertyRNA *items;
  return queue_items(wm, queue, items) ? RNA_property_collection_length(&queue, items) : 0;
}

bool active_failure_present(wmWindowManager *wm)
{
  PointerRNA queue;
  PropertyRNA *items;
  if (!queue_items(wm, queue, items)) {
    return false;
  }
  const int active = read_item_int(&queue, "active_index");
  PointerRNA item;
  if (active < 0 || !RNA_property_collection_lookup_int(&queue, items, active, &item)) {
    return false;
  }
  char state[32] = "";
  read_item_string(&item, "state", state, sizeof(state));
  return state_is(state, "FAILED");
}

float offset_get(wmWindowManager *wm)
{
  if (!mixie_rna::current(wm)) {
    return 0.0f;
  }
  PointerRNA ptr = RNA_id_pointer_create(&wm->id);
  return read_item_float(&ptr, "mixar_queue_offset");
}

QueueData gather_rows(wmWindowManager *wm, const int capacity)
{
  QueueData data;
  PointerRNA queue;
  PropertyRNA *items;
  if (!queue_items(wm, queue, items)) {
    return data;
  }
  data.total = RNA_property_collection_length(&queue, items);
  data.visible = ui::mixar_list_range(data.total, capacity, int(offset_get(wm)));
  data.active_index = read_item_int(&queue, "active_index");
  int index = 0;
  CollectionPropertyIterator iter;
  RNA_property_collection_begin(&queue, items, &iter);
  for (; iter.valid; RNA_property_collection_next(&iter), index++) {
    PointerRNA item = iter.ptr;
    char state[32] = "";
    read_item_string(&item, "state", state, sizeof(state));
    const bool running = state_is(state, "RUNNING_SUBMIT") || state_is(state, "RUNNING_POLL") ||
                         state_is(state, "RUNNING_DOWNLOAD");
    const bool pending = state_is(state, "PENDING") || state_is(state, "PAUSED_AUTH");
    const bool done = state_is(state, "SUCCESS");
    const bool cancelled = state_is(state, "CANCELLED");
    const bool failed = state_is(state, "FAILED") || cancelled;
    data.active += int(running || pending);
    data.running += int(running);
    data.pending += int(pending);
    data.done += int(done);
    data.failed += int(failed && !cancelled);
    data.any_terminal |= done || failed;
    if (index == data.active_index && failed && !cancelled) {
      data.has_selected_failure = true;
      read_failure(&item, data.selected_failure);
    }
    if (index < data.visible.first || index >= data.visible.end()) {
      continue;
    }
    QueueRow row{};
    row.mirror_index = index;
    row.is_running = running;
    row.is_pending = pending;
    row.is_done = done;
    row.is_failed = failed;
    row.is_cancelled = cancelled;
    if (failed && !cancelled) {
      read_failure(&item, row.failure);
    }

    read_item_string(&item, "job_id", row.job_id, sizeof(row.job_id));
    read_item_string(&item, "feature_key", row.feature_key, sizeof(row.feature_key));

    row.title = read_item_std_string(&item, "display_label");
    if (row.title.empty()) {
      row.title = read_item_std_string(&item, "label");
    }
    if (row.title.empty()) {
      row.title = IFACE_("(unnamed)");
    }
    /* Match the UIList's capitalized first letter. ASCII-only on purpose —
     * a multi-byte first char is left alone. */
    if (row.title[0] >= 'a' && row.title[0] <= 'z') {
      row.title[0] = char(row.title[0] - 'a' + 'A');
    }

    char substate[64] = "";
    read_item_string(&item, "substate_text", substate, sizeof(substate));
    status_word(state, substate, row.failure.headline, row.status);
    read_item_string(&item, "type_label", row.type_label, sizeof(row.type_label));
    read_item_string(&item, "model_label", row.model_label, sizeof(row.model_label));
    row.created_epoch = double(read_item_int(&item, "created_epoch"));
    row.elapsed_done = read_item_float(&item, "elapsed_done");

    data.rows.append(std::move(row));
  }
  RNA_property_collection_end(&iter);
  return data;
}

}  // namespace blender::agent_queue
