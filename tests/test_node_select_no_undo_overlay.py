# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pins node-editor selection without undo steps.

Node-editor undo is memfile undo: every step serializes every ID in the file, so its
cost follows the file's object and mesh count, not the node tree being edited (a CAD
car with 29k objects took ~350 ms per step; emptying all 849 materials' node trees
saved only ~17 ms of it). Upstream gives every selection operator `OPTYPE_UNDO`, and a
press-and-drag runs `NODE_OT_select` before the drag starts, so the node trailed the
cursor by that step. The overlay is upstream's `node_select.cc` with each selection
operator's flags fenced by `/* MIXAR-node-select-undo begin */ ... end */` and
`OPTYPE_UNDO` dropped; the selection is kept in the next real edit's snapshot."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPACE_NODE = "source/blender/editors/space_node"
OVERLAY = ROOT / "src" / SPACE_NODE / "node_select.cc"
UPSTREAM_ROOTS = (ROOT / "upstream", ROOT.parents[1] / "upstream")
MIXAR_SPDX = " * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited\n"
MARKED = re.compile(
    r"([ \t]*)/\* MIXAR-node-select-undo begin \*/\n.*?ot->flag = ([^;]*);\n"
    r"[ \t]*/\* MIXAR-node-select-undo end \*/\n",
    re.S,
)
SELECT_OPERATORS = (
    "NODE_OT_select_grouped",
    "NODE_OT_select",
    "NODE_OT_select_box",
    "NODE_OT_select_circle",
    "NODE_OT_select_lasso",
    "NODE_OT_select_all",
    "NODE_OT_select_linked_to",
    "NODE_OT_select_linked_from",
    "NODE_OT_select_same_type_step",
    "NODE_OT_find_node",
)


def _upstream() -> str:
    path = next((r / SPACE_NODE / "node_select.cc" for r in UPSTREAM_ROOTS
                 if (r / SPACE_NODE / "node_select.cc").exists()), None)
    if path is None:
        pytest.skip("upstream submodule not checked out")
    return path.read_text(encoding="utf-8")


def _operator(text: str, name: str) -> str:
    start = text.index(f"void {name}(wmOperatorType *ot)\n")
    return text[start:text.index("\n}\n", start) + 3]


def _restore(match: re.Match) -> str:
    indent, flags = match.groups()
    upstream_flags = {
        "OPTYPE_REGISTER": "OPTYPE_REGISTER | OPTYPE_UNDO",
        "OPTYPE_DEPENDS_ON_CURSOR": "OPTYPE_UNDO | OPTYPE_DEPENDS_ON_CURSOR",
    }[flags]
    return f"{indent}ot->flag = {upstream_flags};\n"


def test_the_overlay_is_upstream_plus_the_marked_hunks():
    """Keep the change fenced so an upstream bump is a re-copy plus re-apply."""
    up = _upstream()
    ov = OVERLAY.read_text(encoding="utf-8")
    assert MIXAR_SPDX in ov
    assert len(MARKED.findall(ov)) == len(SELECT_OPERATORS)
    if MARKED.sub(_restore, ov.replace(MIXAR_SPDX, "", 1)) != up:
        pytest.fail(
            "upstream node_select.cc changed, or an overlay edit is not fenced: re-copy the "
            "upstream file and re-apply the MIXAR-node-select-undo hunks",
            pytrace=False,
        )


@pytest.mark.parametrize("name", SELECT_OPERATORS)
def test_selection_operators_push_no_undo_step(name):
    body = _operator(OVERLAY.read_text(encoding="utf-8"), name)
    assert "MIXAR-node-select-undo begin" in body
    assert "OPTYPE_UNDO" not in re.sub(r"/\*.*?\*/", "", body, flags=re.S)


def test_every_upstream_undo_operator_in_the_file_is_a_selection_operator():
    """A new upstream operator here with undo needs a decision, not a silent copy."""
    up = _upstream()
    with_undo = re.findall(r"void (NODE_OT_\w+)\(wmOperatorType \*ot\)\n\{(?:(?!\n\}\n).)*OPTYPE_UNDO",
                           up, flags=re.S)
    assert sorted(with_undo) == sorted(SELECT_OPERATORS)


# --- The redo guard in `editors/undo/ed_undo.cc` -------------------------------------------
#
# Adjust Last Operation (F9, the HUD, the redo popup) takes the operator's step back and runs
# it again. A step pushed right after an unsaved node selection loads, on that take-back, the
# step before the selection: a re-run move would move the nodes selected before the click.

UNDO = ROOT / "src" / "source/blender/editors/undo/ed_undo.cc"
UNDO_HUNK = re.compile(
    r"/\* MIXAR-node-select-undo begin \*/\n(.*?)/\* MIXAR-node-select-undo end \*/", re.S
)


def _undo_function(text: str, signature: str) -> str:
    start = text.index(signature)
    return text[start:text.index("\n}\n", start) + 3]


def test_the_redo_guard_knows_every_selection_operator_the_overlay_strips():
    text = UNDO.read_text(encoding="utf-8")
    names = _undo_function(text, "static bool ed_undo_is_node_selection_op(")
    assert sorted(re.findall(r'"(NODE_OT_\w+)"', names)) == sorted(SELECT_OPERATORS)


def test_every_push_records_whether_a_selection_went_unsaved_before_it():
    text = UNDO.read_text(encoding="utf-8")
    push = _undo_function(text, "static eUndoPushReturn ed_undo_push_ex(")
    note = push.index("ed_undo_note_pushed_step(wm, push_retval);")
    assert note > push.index("BKE_undosys_step_push")
    assert "MIXAR-node-select-undo begin" in push[:note]
    walk = _undo_function(text, "static bool ed_undo_selection_unsaved(")
    # Stops at the last operator that pushed: only what ran since then counts.
    assert walk.index("OPTYPE_UNDO | OPTYPE_UNDO_GROUPED") < walk.index("ed_undo_is_node_selection_op")
    record = _undo_function(text, "static void ed_undo_note_pushed_step(")
    # A direct BKE push can free steps without an editor notification.
    assert "step_active->mixar_unsaved_selection = ed_undo_selection_unsaved(wm)" in record
    assert "us->mixar_unsaved_selection" in _undo_function(text, "static bool ed_undo_redo_loses_selection(")
    assert "ed_undo_unsaved_selection_steps" not in text


def test_adjust_last_operation_refuses_such_a_step_everywhere():
    text = UNDO.read_text(encoding="utf-8")
    lookup = _undo_function(text, "static bool ed_undo_redo_loses_selection(")
    # The same step the redo would load: the tab's cursor, or the newest step of the name.
    assert "BKE_undosys_tab_cursor(ustack, tab)" in lookup
    assert "BKE_undosys_step_find_by_name(ustack, undoname)" in lookup
    # The UI gate (HUD, redo popup, F9 poll) goes through ED_undo_is_valid ...
    valid = _undo_function(text, "bool ED_undo_is_valid(")
    assert valid.index("ed_undo_redo_loses_selection(C, ustack, undoname)") < valid.index("return ustack")
    # ... and the repeat itself refuses before taking anything back.
    repeat = _undo_function(text, "bool ED_undo_operator_repeat(")
    guard = repeat.index("!ed_undo_redo_loses_selection(C, wm->runtime->undo_stack, op->type->name)")
    assert guard < repeat.index("ed_undo_step_by_name(C, op->type->name")
    assert len(UNDO_HUNK.findall(text)) == 5
