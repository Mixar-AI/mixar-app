/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

#pragma once

#include <string>

#include "BLI_rect.hh"
#include "BLI_string_ref.hh"
#include "BLI_vector.hh"

namespace blender {
struct PointerRNA;
struct bContext;
struct wmOperatorType;
}  // namespace blender

namespace blender::ed::mixie {

/** All offsets are UTF-8 byte offsets into the real text, never display glyphs. */
struct TextboxEdit {
  uint32_t scene_uid;
  int index;
  const void *item;
  std::string original;
  rctf initial;
  int anchor;
  int cursor;
  bool dragging = false;
};

const TextboxEdit *moodboard_textbox_edit(const bContext *C);

/** Keep the same font active while wrapping, measuring, hitting and painting.
 * The owner of the supplied string must outlive the layout. */
class TextboxLayout {
 private:
  bool bold_, italic_;
  int align_;
  float width_, padding_;

 public:
  int font;
  float line_height;
  float ascent;
  Vector<StringRef> lines;
  Vector<int> starts;

  TextboxLayout(PointerRNA *item, const char *text);
  ~TextboxLayout();
  TextboxLayout(const TextboxLayout &) = delete;
  TextboxLayout &operator=(const TextboxLayout &) = delete;
  float height() const;
  float fit_offset(float scale) const;
  float left(int row) const;
  float top(int row) const;
  int row_of(int offset) const;
  int cursor_x(int row, int offset, int thickness = 1) const;
  int hit(int row, float x) const;
  int hit(float x, float from_top) const;
};

rctf moodboard_textbox_rect(PointerRNA *item);
void moodboard_textbox_place(PointerRNA *item, const rctf &rect);
void moodboard_textbox_fit(PointerRNA *item, const char *text, const rctf &initial);
void MIXIE_OT_moodboard_edit_textbox(wmOperatorType *ot);

}  // namespace blender::ed::mixie
