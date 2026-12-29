# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Source-level pins for the key-map API's stale-reference checks.

A script's ``KeyMap`` / ``KeyMapItem`` / ``KeyConfig`` reference outlives the
data when another reference removed it. The ``rna_wm_api.cc`` overlay proves
ownership by address before it reads such a pointer: inside the functions that
already take a report list, and in an overload (``rna_wm_api_mixar_keymap_wrap.hh``)
for those that do not. The standalone suite cannot call the API, so these tests
pin the shape: every function that takes one of these pointers checks it before
its first read, the checks themselves only compare addresses, no refusal formats
text from the refused pointer, and every overload is the one Python reaches.
``tests/test_popup_context_overlay.py`` pins that the overlay is upstream plus
fenced hunks; the running app is covered by ``tests/qa/stale_keymap_e2e.py``.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INTERN = ROOT / "src/source/blender/makesrna/intern"
API = (INTERN / "rna_wm_api.cc").read_text(encoding="utf-8")
CHECKS = (INTERN / "rna_wm_api_mixar_keymap.hh").read_text(encoding="utf-8")
WRAP = (INTERN / "rna_wm_api_mixar_keymap_wrap.hh").read_text(encoding="utf-8")

KEYMAP, ITEM, KEYCONFIG = "rna_mixar_keymap_valid", "rna_mixar_keymap_item_valid", "rna_mixar_keyconfig_valid"
# Functions upstream defines with a report list: checked in place.
IN_PLACE = {
    "rna_KeyMap_item_new": [(KEYMAP, "km")],
    "rna_KeyMap_item_new_from_item": [(KEYMAP, "km"), (ITEM, "kmi_src")],
    "rna_KeyMap_item_new_modal": [(KEYMAP, "km")],
    "rna_KeyMap_item_remove": [(KEYMAP, "km")],
    "rna_KeyMap_item_find_match": [(KEYMAP, "km_base"), (KEYMAP, "km_match")],
    "rna_KeyMaps_new": [(KEYCONFIG, "keyconf")],
    "rna_KeyMaps_remove": [(KEYCONFIG, "keyconfig")],
}
# Functions upstream defines without one: function -> (python name, checks of the overload).
OVERLOADED = {
    "rna_KeyMapItem_compare": ("compare", [(ITEM, "k1"), (ITEM, "k2")]),
    "rna_KeyMapItem_to_string": ("to_string", [(ITEM, "kmi")]),
    "rna_keymap_active": ("active", [(KEYMAP, "km")]),
    "rna_keymap_restore_to_default": ("restore_to_default", [(KEYMAP, "km")]),
    "rna_keymap_restore_item_to_default": ("restore_item_to_default", [(KEYMAP, "km"), (ITEM, "kmi")]),
    "WM_keymap_item_find_id": ("from_id", [(KEYMAP, "km")]),
    "rna_KeyMap_item_find_from_operator": ("find_from_operator", [(KEYMAP, "km")]),
    "rna_KeyMap_item_match_event": ("match_event", [(KEYMAP, "km")]),
    "rna_KeyMaps_find": ("find", [(KEYCONFIG, "keyconf")]),
    "rna_KeyMaps_find_match": ("find_match", [(KEYCONFIG, "keyconf"), (KEYMAP, "km_match")]),
    "rna_KeyMaps_clear": ("clear", [(KEYCONFIG, "keyconfig")]),
}


def _definition(src: str, name: str) -> tuple[str, str]:
    """(parameters, body) of the first definition of `name`."""
    match = re.search(r"\b" + re.escape(name) + r"\(([^;{}]*)\)\s*\{", src)
    assert match, name
    depth = 0
    for index in range(match.end() - 1, len(src)):
        depth += {"{": 1, "}": -1}.get(src[index], 0)
        if depth == 0:
            return match.group(1), src[match.end():index]
    raise AssertionError(name)


def _code(text: str) -> str:
    """Without comments and without what `#if 0` compiles out."""
    text = re.sub(r"^#\s*if 0\n.*?^#\s*endif\n", "", text, flags=re.S | re.M)
    return re.sub(r"/\*.*?\*/|//[^\n]*", "", text, flags=re.S)


def _checked_first(function: str, body: str, checks) -> None:
    for check, pointer in checks:
        call = re.search(re.escape(check) + r"\((?:[^(),]+, )?" + re.escape(pointer) + r", reports\)", body)
        assert call, f"{function} never checks `{pointer}`"
        # Any other use of the pointer (a read, or handing it to a callee) comes after its check.
        use = re.search(r"\b" + re.escape(pointer) + r"\b(?!, reports\))", body)
        assert use is None or call.start() < use.start(), f"{function} uses `{pointer}` before checking it"
        assert re.search(re.escape(check) + r"[^;{]*\)\s*\{[^}]*\breturn\b", body), f"{function} goes on after a refusal"


@pytest.mark.parametrize("function", sorted(IN_PLACE))
def test_a_pointer_is_checked_before_it_is_read(function):
    parameters, body = _definition(API, function)
    assert "ReportList *reports" in parameters
    _checked_first(function, _code(body), IN_PLACE[function])


@pytest.mark.parametrize("function", sorted(OVERLOADED))
def test_an_overload_checks_then_runs_upstreams_function(function):
    parameters, body = _definition(WRAP, function)
    body = _code(body)
    assert "ReportList *reports" in parameters
    if not function.startswith("WM_"):  # the window manager's own function is defined elsewhere
        assert "ReportList" not in _definition(API, function)[0], (
            f"upstream's {function} takes a report list now: check it in place and drop the overload")
    _checked_first(function, body, OVERLOADED[function][1])
    assert re.search(r"\b" + re.escape(function) + r"\(", body), f"the overload never runs upstream's {function}"


@pytest.mark.parametrize("function", sorted(OVERLOADED))
def test_python_reaches_the_overload(function):
    """Only `FUNC_USE_REPORTS` makes the generated call pass the report list."""
    python_name = OVERLOADED[function][0]
    match = re.search(r'RNA_def_function\(\s*srna,\s*"' + python_name + r'",\s*"' + function + r'"\);\n'
                      r"(.*?)(?=\n  func = RNA_def_function|\n\}\n)", API, flags=re.S)
    assert match, function
    assert "FUNC_USE_REPORTS" in match.group(1), function


def test_no_keymap_function_is_left_out():
    start = API.index("void RNA_api_keymap(StructRNA *srna)")
    end = API.index("void RNA_api_keyconfigs(StructRNA *srna)")
    bound = set(re.findall(r'RNA_def_function\(\s*srna,\s*"\w+",\s*"(\w+)"\)', API[start:end]))
    assert bound - set(IN_PLACE) - set(OVERLOADED) == {"rna_KeyMaps_find_modal"}  # takes no key-map
    assert WRAP.count("\nstatic ") == len(OVERLOADED)
    # The overloads see the functions they wrap: included after the last of them.
    assert API.index("static void rna_KeyMaps_clear(") < API.index('#  include "rna_wm_api_mixar_keymap_wrap.hh"')
    assert API.count("/* MIXAR-STALE-KEYMAP begin */") == API.count("/* MIXAR-STALE-KEYMAP end */")


def test_the_checks_only_compare_addresses():
    for name in ("rna_mixar_keyconfig_is_owned", "rna_mixar_keymap_is_owned"):
        body = _code(_definition(CHECKS, name)[1])
        argument = "keyconf" if "keyconfig" in name else "km"
        assert not re.search(r"\b" + argument + r"\s*(->|\.)", body), f"{name} reads `{argument}`"
        assert not re.search(r"\*\s*" + argument + r"\b", body), f"{name} reads `{argument}`"
    body = _code(_definition(CHECKS, "rna_mixar_keymap_item_is_owned")[1])
    assert not re.search(r"\bkmi\s*(->|\.)", body)
    # The hint is an address too: proven owned again before its items are walked.
    assert body.index("rna_mixar_keymap_is_owned(km_hint)") < body.index("km_hint->items")
    # Both homes of a key-map are searched: the key configurations and the preferences.
    for name in ("rna_mixar_keymap_is_owned", "rna_mixar_keymap_item_is_owned"):
        body = _definition(CHECKS, name)[1]
        assert "runtime->keyconfigs" in body and "U.user_keymaps" in body, name


def test_a_refusal_takes_no_text_from_the_refused_pointer():
    for name in ("rna_mixar_keyconfig_valid", "rna_mixar_keymap_valid", "rna_mixar_keymap_item_valid"):
        body = _code(_definition(CHECKS, name)[1])
        assert "BKE_report(" in body and "BKE_reportf" not in body and "->" not in body, name
    # Upstream's own "not found" reports format the missing pointer's name: compiled out.
    removal = _code(_definition(API, "rna_KeyMap_item_remove")[1])
    assert "kmi->" not in removal
    assert '"KeyMapItem not found in KeyMap \'%s\'", km->idname' in removal
    removal = _code(_definition(API, "rna_KeyMaps_remove")[1])
    assert "keymap->" not in removal
    assert '"KeyMap not found in KeyConfig \'%s\'", keyconfig->idname' in removal
    removal = _code(_definition(API, "rna_KeyConfig_remove")[1])
    assert "keyconf->" not in removal and "BKE_reportf" not in removal


def test_a_removed_modal_keymap_is_not_handed_out():
    body = _code(_definition(API, "rna_KeyMaps_find_modal")[1])
    assert body.index("rna_mixar_keymap_is_owned(ot->modalkeymap)") < body.index("return ot->modalkeymap")
