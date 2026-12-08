# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Source-level pins: list items and table cells in agent replies are selectable.

Mixar-AI/mixar-backend#2096 ("unable to select or copy text"). Transcript
selection maps a click against the rect the markdown draw pass recorded for
each text segment (``mixie_chat_md_seg_record``). Paragraphs, headings, quotes
and code cards recorded one; bullet lists and tables recorded none, so a drag
over a list item or a table cell selected nothing and Ctrl/Cmd+C copied
nothing. The C++ overlay cannot be compiled from this suite, so these tests
read the sources; ``mixar-qa-harness`` ``transcript_select_copy_e2e`` drives
the real drag + Ctrl+C.
"""

from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
CHAT = ROOT / "src/source/blender/editors/space_mixie_chat"
MARKDOWN_CC = CHAT / "mixie_chat_markdown.cc"
TABLE_CC = CHAT / "mixie_chat_table.cc"
CODE_COPY_CC = CHAT / "mixie_chat_code_copy.cc"
INTERN_HH = CHAT / "mixie_chat_intern.hh"


def _fn(src: str, signature: str) -> str:
    start = src.index(signature)
    body = src.index("{", start)
    depth = 0
    for i in range(body, len(src)):
        depth += {"{": 1, "}": -1}.get(src[i], 0)
        if depth == 0:
            return src[start:i + 1]
    raise AssertionError(f"unterminated {signature}")


def test_each_list_item_records_its_own_hit_rect():
    body = _fn(MARKDOWN_CC.read_text(encoding="utf-8"), "static float draw_list(")
    assert re.search(r"mixie_chat_md_seg_record\(&text_rect,\s*/\*mono=\*/false,\s*"
                     r"style->font_size,\s*i,\s*MarkdownTextLayout::ListItem\)", body)
    # The rect must be the item's drawn height, not the 100000 px measure rect.
    assert "text_rect.ymin = current_y - text_height;" in body


def test_each_table_cell_records_its_own_hit_rect():
    body = _fn(TABLE_CC.read_text(encoding="utf-8"), "float chat_ui_draw_table(")
    assert "row_idx * MARKDOWN_TABLE_MAX_COLS + c" in body
    assert "mixie_chat_md_seg_record(" in body


def test_hits_and_lookup_share_one_unit_encoding():
    intern = INTERN_HH.read_text(encoding="utf-8")
    assert "return seg_index | ((item + 1) << 16);" in intern
    assert "int font_size, int item = -1," in intern
    code_copy = CODE_COPY_CC.read_text(encoding="utf-8")
    record = _fn(code_copy, "void mixie_chat_md_seg_record(")
    assert "hit.seg_index = mixie_chat_md_unit(g_collect_seg, item);" in record
    lookup = _fn(code_copy, "const char *chat_ui_markdown_segment_text(")
    assert "const int item = (seg_index >> 16) - 1;" in lookup
    assert "seg_index &= 0xFFFF;" in lookup
    assert "segments[seg_index].items[item]" in lookup
    assert "chat_ui_table_cell_text(segments[seg_index].text, item)" in lookup
    # Code-copy chips address whole code blocks; a unit never resolves for them.
    assert lookup.index("if (code_only) {") < lookup.index("MD_SEGMENT_LIST")


def test_table_cell_lookup_numbers_rows_like_the_draw_pass():
    src = TABLE_CC.read_text(encoding="utf-8")
    lookup = _fn(src, "const char *chat_ui_table_cell_text(")
    draw = _fn(src, "float chat_ui_draw_table(")
    # Both skip empty lines before counting a row.
    assert "line_end != line && row_idx++ == row" in lookup
    assert "if (line_end == line) {" in draw
    assert "extract_cell(line, line_end, col, cell, sizeof(cell));" in lookup
