/* SPDX-FileCopyrightText: 2025 Blender Authors
 * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup spmixiechat
 *
 * RNA property cache for chat message properties.
 * Caches PropertyRNA pointers to avoid repeated lookups during drawing.
 */

#include "ED_mixie_rna.hh"
#include "RNA_access.hh"

#include "mixie_chat_intern.hh"
/* Mixar 5.2 port: namespace wrap. */
namespace blender {

/* -------------------------------------------------------------------- */
/** \name Property Cache Globals
 * \{ */

ChatMessageProps g_msg_props = {};
ChatAttachmentProps g_att_props = {};
ChatTodoItemProps g_todo_props = {};
ChatActionItemProps g_action_props = {};
ChatImageItemProps g_image_props = {};
ChatStepItemProps g_step_props = {};

/** \} */

/* -------------------------------------------------------------------- */
/** \name Property Cache Initialization
 * \{ */

void init_message_property_cache(PointerRNA *msg_ptr) {
  if (g_msg_props.initialized) {
    return;
  }

  /* Legacy properties */
  g_msg_props.sender = mixie_rna::property(msg_ptr, "sender", PROP_ENUM);
  g_msg_props.text = mixie_rna::property(msg_ptr, "text", PROP_STRING);
  g_msg_props.attachments = mixie_rna::property(msg_ptr, "attachments", PROP_COLLECTION);
  g_msg_props.message_type = mixie_rna::property(msg_ptr, "message_type", PROP_ENUM);
  g_msg_props.metadata = mixie_rna::property(msg_ptr, "metadata", PROP_STRING);

  /* Slot-based properties */
  g_msg_props.bubble_id = mixie_rna::property(msg_ptr, "bubble_id", PROP_STRING);
  g_msg_props.loader_visible = mixie_rna::property(msg_ptr, "loader_visible", PROP_BOOLEAN);
  g_msg_props.loader_texts = mixie_rna::property(msg_ptr, "loader_texts", PROP_STRING);
  g_msg_props.loader_rotate_ms = mixie_rna::property(msg_ptr, "loader_rotate_ms", PROP_INT);
  g_msg_props.loader_current_index = mixie_rna::property(msg_ptr, "loader_current_index", PROP_INT);
  g_msg_props.loader_spinner_index = mixie_rna::property(msg_ptr, "loader_spinner_index", PROP_INT);
  g_msg_props.content = mixie_rna::property(msg_ptr, "content", PROP_STRING);
  g_msg_props.ephemeral = mixie_rna::property(msg_ptr, "ephemeral", PROP_STRING);
  g_msg_props.todo_items = mixie_rna::property(msg_ptr, "todo_items", PROP_COLLECTION);
  g_msg_props.action_items = mixie_rna::property(msg_ptr, "action_items", PROP_COLLECTION);
  g_msg_props.image_items = mixie_rna::property(msg_ptr, "image_items", PROP_COLLECTION);

  /* Feedback properties */
  g_msg_props.feedback_visible = mixie_rna::property(msg_ptr, "feedback_visible", PROP_BOOLEAN);
  g_msg_props.feedback_rating = mixie_rna::property(msg_ptr, "feedback_rating", PROP_INT);
  g_msg_props.feedback_comment_expanded =
      mixie_rna::property(msg_ptr, "feedback_comment_expanded", PROP_BOOLEAN);
  g_msg_props.feedback_status = mixie_rna::property(msg_ptr, "feedback_status", PROP_INT);
  g_msg_props.feedback_submitted_comment =
      mixie_rna::property(msg_ptr, "feedback_submitted_comment", PROP_STRING);
  g_msg_props.feedback_comment = mixie_rna::property(msg_ptr, "feedback_comment", PROP_STRING);

  g_msg_props.step_items = mixie_rna::property(msg_ptr, "step_items", PROP_COLLECTION);
  g_msg_props.steps_summary = mixie_rna::property(msg_ptr, "steps_summary", PROP_STRING);
  g_msg_props.steps_collapsed = mixie_rna::property(msg_ptr, "steps_collapsed", PROP_BOOLEAN);
  g_msg_props.images_collapsed = mixie_rna::property(msg_ptr, "images_collapsed", PROP_BOOLEAN);
  g_msg_props.thinking_text = mixie_rna::property(msg_ptr, "thinking_text", PROP_STRING);
  g_msg_props.thinking_active = mixie_rna::property(msg_ptr, "thinking_active", PROP_BOOLEAN);
  g_msg_props.thinking_duration_ms =
      mixie_rna::property(msg_ptr, "thinking_duration_ms", PROP_INT);
  g_msg_props.thinking_collapsed =
      mixie_rna::property(msg_ptr, "thinking_collapsed", PROP_BOOLEAN);
  g_msg_props.delivery_hint = mixie_rna::property(msg_ptr, "delivery_hint", PROP_STRING);

  g_msg_props.initialized = true;

}

void init_todo_item_property_cache(PointerRNA *item_ptr) {
  if (g_todo_props.initialized) {
    return;
  }
  g_todo_props.item_id = mixie_rna::property(item_ptr, "item_id", PROP_STRING);
  g_todo_props.text = mixie_rna::property(item_ptr, "text", PROP_STRING);
  g_todo_props.status = mixie_rna::property(item_ptr, "status", PROP_ENUM);
  g_todo_props.initialized = true;
}

void init_step_item_property_cache(PointerRNA *item_ptr) {
  if (g_step_props.initialized) {
    return;
  }
  g_step_props.item_id = mixie_rna::property(item_ptr, "item_id", PROP_STRING);
  g_step_props.kind = mixie_rna::property(item_ptr, "kind", PROP_ENUM);
  g_step_props.label = mixie_rna::property(item_ptr, "label", PROP_STRING);
  g_step_props.target = mixie_rna::property(item_ptr, "target", PROP_STRING);
  g_step_props.detail = mixie_rna::property(item_ptr, "detail", PROP_STRING);
  g_step_props.status = mixie_rna::property(item_ptr, "status", PROP_ENUM);
  g_step_props.expanded = mixie_rna::property(item_ptr, "expanded", PROP_BOOLEAN);
  g_step_props.initialized = true;
}

void init_action_item_property_cache(PointerRNA *item_ptr) {
  if (g_action_props.initialized) {
    return;
  }
  g_action_props.label = mixie_rna::property(item_ptr, "label", PROP_STRING);
  g_action_props.value = mixie_rna::property(item_ptr, "value", PROP_STRING);
  g_action_props.style = mixie_rna::property(item_ptr, "style", PROP_ENUM);
  /* Optional (asset-picker thumbnails) — null with an older scripts overlay. */
  g_action_props.image = mixie_rna::property(item_ptr, "image", PROP_STRING);
  g_action_props.initialized = true;
}

void init_image_item_property_cache(PointerRNA *item_ptr) {
  if (g_image_props.initialized) {
    return;
  }
  g_image_props.url = mixie_rna::property(item_ptr, "url", PROP_STRING);
  g_image_props.alt = mixie_rna::property(item_ptr, "alt", PROP_STRING);
  g_image_props.caption = mixie_rna::property(item_ptr, "caption", PROP_STRING);
  g_image_props.thumbnail_url = mixie_rna::property(item_ptr, "thumbnail_url", PROP_STRING);
  g_image_props.local_path = mixie_rna::property(item_ptr, "local_path", PROP_STRING);
  g_image_props.width = mixie_rna::property(item_ptr, "width", PROP_FLOAT);
  g_image_props.height = mixie_rna::property(item_ptr, "height", PROP_FLOAT);
  g_image_props.step_id = mixie_rna::property(item_ptr, "step_id", PROP_STRING);
  g_image_props.initialized = true;
}

void init_attachment_property_cache(PointerRNA *att_ptr) {
  if (g_att_props.initialized) {
    return;
  }

  g_att_props.image_path = mixie_rna::property(att_ptr, "image_path", PROP_STRING);
  g_att_props.image_source = mixie_rna::property(att_ptr, "image_source", PROP_ENUM);
  g_att_props.display_name = mixie_rna::property(att_ptr, "display_name", PROP_STRING);
  g_att_props.initialized = true;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Property Cache Reset
 * \{ */

void mixie_chat_clear_property_caches() {
  /* Reset message props */
  g_msg_props = {};

  /* Reset attachment props */
  g_att_props = {};

  /* Reset slot item props */
  g_todo_props = {};
  g_action_props = {};
  g_image_props = {};
  g_step_props = {};
}

/** \} */
}  // namespace blender
