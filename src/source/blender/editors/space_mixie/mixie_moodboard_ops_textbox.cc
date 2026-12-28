/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup spmixie
 * Inline editing for both Moodboard hosts. The modal owns the UTF-8 selection
 * and the rollback snapshot. Only the user's words go into the scene.
 */

#include "mixie_moodboard_ops_common.hh"
#include "mixie_moodboard_textbox.hh"

#include "BLI_math_constants.hh"
#include "BLI_string_cursor_utf8.hh"
#include "BLI_string_utf8.hh"

namespace blender::ed::mixie {

const TextboxEdit *moodboard_textbox_edit(const bContext *C)
{
  wmWindow *win = CTX_wm_window(C);
  wmOperatorType *type = WM_operatortype_find("MIXIE_OT_moodboard_edit_textbox", true);
  wmOperator *op = win && type ? WM_operator_find_modal_by_type(win, type) : nullptr;
  return op ? static_cast<TextboxEdit *>(op->customdata) : nullptr;
}

static bool lookup(Scene *scene, const int index, PointerRNA *item)
{
  PointerRNA ptr = RNA_id_pointer_create(&scene->id);
  PropertyRNA *prop = RNA_struct_find_property(&ptr, "mixie_moodboard_textboxes");
  return index >= 0 && prop && RNA_property_collection_lookup_int(&ptr, prop, index, item);
}

static int index_for(wmOperator *op, Scene *scene)
{
  const int index = RNA_int_get(op->ptr, "index");
  if (index != -1) {
    return index;
  }
  PointerRNA ptr = RNA_id_pointer_create(&scene->id);
  int i = 0, selected = -1;
  RNA_BEGIN (&ptr, box, "mixie_moodboard_textboxes") {
    if (RNA_boolean_get(&box, "selected")) {
      selected = i;
      break;
    }
    i++;
  }
  RNA_END;
  return selected;
}

static void redraw(bContext *C)
{
  if (ARegion *region = CTX_wm_region(C)) {
    ED_region_tag_redraw(region);
  }
}

static wmOperatorStatus textbox_exec(bContext *C, wmOperator *op)
{
  Scene *scene = CTX_data_scene(C);
  PointerRNA box;
  if (!scene || !lookup(scene, index_for(op, scene), &box)) {
    BKE_report(op->reports, RPT_WARNING, "Invalid text box index");
    return OPERATOR_CANCELLED;
  }
  const std::string value = RNA_string_get(op->ptr, "text");
  RNA_string_set(&box, "text", value.c_str());
  moodboard_textbox_fit(&box, value.c_str(), moodboard_textbox_rect(&box));
  redraw(C);
  return OPERATOR_FINISHED;
}

static wmOperatorStatus textbox_invoke(bContext *C, wmOperator *op, const wmEvent * /*event*/)
{
  if (RNA_struct_property_is_set(op->ptr, "text")) {
    return textbox_exec(C, op);
  }
  Scene *scene = CTX_data_scene(C);
  const int index = scene ? index_for(op, scene) : -1;
  PointerRNA box;
  if (!scene || moodboard_textbox_edit(C) || !lookup(scene, index, &box)) {
    BKE_report(op->reports, RPT_WARNING, "No text box selected");
    return OPERATOR_CANCELLED;
  }

  PointerRNA ptr = RNA_id_pointer_create(&scene->id);
  RNA_BEGIN (&ptr, other, "mixie_moodboard_textboxes") {
    RNA_boolean_set(&other, "selected", other.data == box.data);
  }
  RNA_END;

  auto *edit = MEM_new<TextboxEdit>(__func__);
  edit->scene_uid = scene->id.session_uid;
  edit->index = index;
  edit->item = box.data;
  edit->original = RNA_string_get(&box, "text");
  edit->initial = moodboard_textbox_rect(&box);
  edit->anchor = 0;
  edit->cursor = int(edit->original.size());
  moodboard_textbox_fit(&box, edit->original.c_str(), edit->initial);
  op->customdata = edit;
  WM_event_add_modal_handler(C, op);
  redraw(C);
  return OPERATOR_RUNNING_MODAL;
}

static void finish(bContext *C, wmOperator *op)
{
  MEM_delete(static_cast<TextboxEdit *>(op->customdata));
  op->customdata = nullptr;
  redraw(C);
}

static void textbox_cancel(bContext *C, wmOperator *op)
{
  const auto *edit = static_cast<const TextboxEdit *>(op->customdata);
  if (!edit) {
    return;
  }
  /* A scene change must never roll a draft back onto another tab's box. */
  auto *scene = reinterpret_cast<Scene *>(
      BKE_libblock_find_session_uid(CTX_data_main(C), ID_SCE, edit->scene_uid));
  PointerRNA box;
  if (scene && lookup(scene, edit->index, &box) && box.data == edit->item) {
    RNA_string_set(&box, "text", edit->original.c_str());
    moodboard_textbox_place(&box, edit->initial);
  }
  finish(C, op);
}

static bool pointer_select(ARegion *region,
                           PointerRNA *box,
                           TextboxEdit &edit,
                           const wmEvent *event,
                           const std::string &text)
{
  float vx, vy;
  ui::view2d_region_to_view(&region->v2d,
                            event->xy[0] - region->winrct.xmin,
                            event->xy[1] - region->winrct.ymin,
                            &vx, &vy);
  const rctf rect = moodboard_textbox_rect(box);
  const float rad = -DEG2RADF(RNA_float_get(box, "rotation"));
  const float dx = vx - BLI_rctf_cent_x(&rect), dy = vy - BLI_rctf_cent_y(&rect);
  const float width = BLI_rctf_size_x(&rect), height = BLI_rctf_size_y(&rect);
  const float x = 0.5f * width + dx * std::cos(rad) - dy * std::sin(rad);
  const float y = 0.5f * height - dx * std::sin(rad) - dy * std::cos(rad);
  if (!edit.dragging) {
    const float corner = MOODBOARD_HANDLE_TOLERANCE_PX / ui::view2d_scale_get_x(&region->v2d);
    if (x < 0 || x > width || y < 0 || y > height ||
        (std::min(x, width - x) <= corner && std::min(y, height - y) <= corner))
    {
      return false; /* Finish and let the same press start a resize or another action. */
    }
  }
  const TextboxLayout layout(box, text.c_str());
  edit.cursor = layout.hit(x, y);
  if (!edit.dragging && !(event->modifier & KM_SHIFT)) {
    edit.anchor = edit.cursor;
  }
  edit.dragging = true;
  return true;
}

static void move_caret(PointerRNA *box,
                       TextboxEdit &edit,
                       const std::string &text,
                       const wmEvent *event)
{
  const bool shift = (event->modifier & KM_SHIFT) != 0;
  const bool command = (event->modifier & (KM_CTRL | KM_OSKEY)) != 0;
  if (ELEM(event->type, EVT_LEFTARROWKEY, EVT_RIGHTARROWKEY)) {
    const bool left = event->type == EVT_LEFTARROWKEY;
    if (!shift && edit.anchor != edit.cursor) {
      edit.cursor = left ? std::min(edit.anchor, edit.cursor) : std::max(edit.anchor, edit.cursor);
    }
    else {
      BLI_str_cursor_step_utf8(text.c_str(),
                               int(text.size()),
                               &edit.cursor,
                               left ? STRCUR_DIR_PREV : STRCUR_DIR_NEXT,
                               command ? STRCUR_JUMP_DELIM : STRCUR_JUMP_NONE,
                               true);
    }
  }
  else {
    const TextboxLayout layout(box, text.c_str());
    const int row = layout.row_of(edit.cursor);
    if (event->type == EVT_HOMEKEY) {
      edit.cursor = command ? 0 : layout.starts[row];
    }
    else if (event->type == EVT_ENDKEY) {
      edit.cursor = command ? int(text.size()) : layout.starts[row] + int(layout.lines[row].size());
    }
    else {
      const float x = layout.left(row) + layout.cursor_x(row, edit.cursor);
      const int next = row + (event->type == EVT_UPARROWKEY ? -1 : 1);
      edit.cursor = layout.hit(std::clamp(next, 0, int(layout.lines.size()) - 1), x);
    }
  }
  if (!shift) {
    edit.anchor = edit.cursor;
  }
}

static void replace_range(PointerRNA *box,
                          TextboxEdit &edit,
                          std::string &text,
                          const char *insert)
{
  const int start = std::min(edit.anchor, edit.cursor);
  const int end = std::max(edit.anchor, edit.cursor);
  const int limit = RNA_property_string_maxlength(RNA_struct_find_property(box, "text"));
  const int room = limit - 1 - (int(text.size()) - (end - start));
  /* A full box can still replace a selection. Never split a pasted UTF-8 character. */
  char buffer[1024];
  const int added = int(BLI_strncpy_utf8_rlen(buffer, insert, std::clamp(room + 1, 1, 1024)));
  if (insert[0] && !added) {
    return;
  }
  text.replace(start, end - start, buffer, added);
  edit.anchor = edit.cursor = start + added;
  RNA_string_set(box, "text", text.c_str());
  moodboard_textbox_fit(box, text.c_str(), edit.initial);
}

static void type_key(PointerRNA *box, TextboxEdit &edit, std::string &text, const wmEvent *event)
{
  const bool command = (event->modifier & (KM_CTRL | KM_OSKEY)) != 0;
  const int length = int(text.size());
  if (command && event->type == EVT_AKEY) {
    edit.anchor = 0;
    edit.cursor = length;
  }
  else if (command && ELEM(event->type, EVT_CKEY, EVT_XKEY)) {
    const int start = std::min(edit.anchor, edit.cursor);
    const int end = std::max(edit.anchor, edit.cursor);
    if (start != end) {
      WM_clipboard_text_set(text.substr(start, end - start).c_str(), false);
      if (event->type == EVT_XKEY) {
        replace_range(box, edit, text, "");
      }
    }
  }
  else if (command && event->type == EVT_VKEY) {
    int size;
    if (char *clipboard = WM_clipboard_text_get(false, true, &size)) {
      /* The box holds at most 1023 bytes. Stop scanning as soon as it is full. */
      int n = 0;
      for (int i = 0; i < size && clipboard[i] && n < 1027; i++) {
        const char ch = clipboard[i];
        if (ch != '\r') {
          clipboard[n++] = ch == '\t' ? ' ' : ch;
        }
      }
      if (n) {
        clipboard[n] = '\0';
        replace_range(box, edit, text, clipboard);
      }
      MEM_delete_void(static_cast<void *>(clipboard));
    }
  }
  else if (ELEM(event->type, EVT_LEFTARROWKEY, EVT_RIGHTARROWKEY, EVT_UPARROWKEY,
                EVT_DOWNARROWKEY, EVT_HOMEKEY, EVT_ENDKEY))
  {
    move_caret(box, edit, text, event);
  }
  else if (ELEM(event->type, EVT_BACKSPACEKEY, EVT_DELKEY)) {
    if (edit.anchor == edit.cursor) {
      const bool back = event->type == EVT_BACKSPACEKEY;
      BLI_str_cursor_step_utf8(text.c_str(),
                               length,
                               &edit.anchor,
                               back ? STRCUR_DIR_PREV : STRCUR_DIR_NEXT,
                               command ? STRCUR_JUMP_DELIM : STRCUR_JUMP_NONE,
                               true);
    }
    if (edit.anchor != edit.cursor) {
      replace_range(box, edit, text, "");
    }
  }
  else if (ELEM(event->type, EVT_RETKEY, EVT_PADENTER)) {
    replace_range(box, edit, text, "\n");
  }
  else if ((!command || (event->modifier & KM_ALT)) && uchar(event->utf8_buf[0]) >= 32) {
    /* utf8_buf holds one code point and is not necessarily NUL terminated. */
    const int n = BLI_str_utf8_size_safe(event->utf8_buf);
    const std::string input(event->utf8_buf, n);
    replace_range(box, edit, text, input.c_str());
  }
}

static wmOperatorStatus textbox_modal(bContext *C, wmOperator *op, const wmEvent *event)
{
  auto &edit = *static_cast<TextboxEdit *>(op->customdata);
  Scene *scene = CTX_data_scene(C);
  ARegion *region = CTX_wm_region(C);
  if (!scene || scene->id.session_uid != edit.scene_uid || !region ||
      (event->type == EVT_ESCKEY && event->val == KM_PRESS))
  {
    textbox_cancel(C, op);
    return OPERATOR_CANCELLED;
  }
  if (ISTIMER(event->type) || ELEM(event->type, WHEELUPMOUSE, WHEELDOWNMOUSE, WHEELLEFTMOUSE,
                                  WHEELRIGHTMOUSE, MOUSEPAN, MOUSEZOOM, MIDDLEMOUSE))
  {
    return OPERATOR_PASS_THROUGH;
  }
  if (event->type == LEFTMOUSE && event->val == KM_RELEASE) {
    edit.dragging = false;
    return OPERATOR_RUNNING_MODAL;
  }
  const bool moving = event->type == MOUSEMOVE && edit.dragging;
  if (!moving && event->val != KM_PRESS && event->type != WINDEACTIVATE) {
    return OPERATOR_RUNNING_MODAL;
  }

  PointerRNA box;
  if (!lookup(scene, edit.index, &box) || box.data != edit.item) {
    finish(C, op);
    return OPERATOR_CANCELLED;
  }
  std::string text = RNA_string_get(&box, "text");
  edit.anchor = std::clamp(edit.anchor, 0, int(text.size()));
  edit.cursor = std::clamp(edit.cursor, 0, int(text.size()));
  const bool click = event->type == LEFTMOUSE || moving;
  const bool add_next = event->type == EVT_TKEY && (event->modifier & (KM_CTRL | KM_OSKEY));
  const bool pass = add_next || event->type == RIGHTMOUSE || event->type == WINDEACTIVATE ||
                    (click && !pointer_select(region, &box, edit, event, text));
  if (pass || event->type == EVT_TABKEY ||
      (ELEM(event->type, EVT_RETKEY, EVT_PADENTER) && !(event->modifier & KM_SHIFT)))
  {
    const bool changed = text != edit.original;
    if (!changed) {
      moodboard_textbox_place(&box, edit.initial);
    }
    finish(C, op);
    const wmOperatorStatus result = changed ? OPERATOR_FINISHED : OPERATOR_CANCELLED;
    return pass ? result | OPERATOR_PASS_THROUGH : result;
  }
  if (!click) {
    type_key(&box, edit, text, event);
  }
  redraw(C);
  return OPERATOR_RUNNING_MODAL;
}

void MIXIE_OT_moodboard_edit_textbox(wmOperatorType *ot)
{
  ot->name = "Edit Text Box";
  ot->idname = "MIXIE_OT_moodboard_edit_textbox";
  ot->description = "Edit the text directly — type to replace, Enter to confirm, Esc to cancel";
  ot->invoke = textbox_invoke;
  ot->exec = textbox_exec;
  ot->modal = textbox_modal;
  ot->cancel = textbox_cancel;
  ot->flag = OPTYPE_UNDO;

  PropertyRNA *prop = RNA_def_int(ot->srna, "index", -1, -1, INT_MAX, "Index",
                                  "Index of the text box to edit", -1, INT_MAX);
  RNA_def_property_flag(prop, PROP_SKIP_SAVE);
  prop = RNA_def_string(ot->srna, "text", nullptr, 1024, "Text",
                        "New text content (set to edit non-interactively)");
  RNA_def_property_flag(prop, PROP_SKIP_SAVE);
}

}  // namespace blender::ed::mixie
