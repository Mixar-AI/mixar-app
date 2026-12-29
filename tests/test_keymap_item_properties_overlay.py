# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pins the MIXAR-2397 key-map item overlays (mixar-backend#2397).

Unregistering an operator frees its properties type, while key-map items keep pointing
at it until the next key-config update. An add-on that unregisters its operators and
then reads `kmi.properties.name` crashed the app in `RNA_struct_find_property`.
The running-app proof is the QA harness scenario `crash_2397_hotkey_unregister_e2e`.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src/source/blender"
MIXAR_SPDX = " * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited\n"
MARKED = re.compile(r"[ \t]*/\* MIXAR-2397 begin \*/\n.*?[ \t]*/\* MIXAR-2397 end \*/\n", re.S)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _body(text: str, signature: str) -> str:
    start = text.index(signature + "\n{")
    return text[start : text.index("\n}\n", start)]


def test_rna_wm_overlay_only_differs_from_upstream_in_the_marked_hunk():
    rel = "source/blender/makesrna/intern/rna_wm.cc"
    bases = (ROOT / "upstream", ROOT.parents[1] / "upstream",
             ROOT.parents[1] / "mixar-texture-painting/upstream")
    upstream = next((_read(base / rel) for base in bases if (base / rel).exists()), None)
    if upstream is None:
        pytest.skip("no upstream checkout")
    overlay = _read(ROOT / "src" / rel)
    assert overlay.count("/* MIXAR-2397 begin */") == 1
    restored = MARKED.sub("    return *(kmi->ptr);\n", overlay.replace(MIXAR_SPDX, "", 1))
    assert restored == upstream


def test_keymap_item_properties_use_the_registered_operator_type():
    body = _body(_read(SRC / "makesrna/intern/rna_wm.cc"),
                 "static PointerRNA rna_KeyMapItem_properties_get(PointerRNA *ptr)")
    assert "WM_operatortype_find(kmi->idname, true)" in body
    assert "properties_ptr.type = ot ? ot->srna : RNA_OperatorProperties;" in body
    # The stored type may be freed: it is replaced, never read.
    assert "ptr->type" not in body
    assert "return *(kmi->ptr);" not in body


def test_kept_wrappers_are_released_before_the_type_is_freed():
    registry = _read(SRC / "python/intern/bpy_rna_node_liveness.cc")
    key = _body(registry, "const void *key_address(const PointerRNA &slot)")
    # Operator properties can have a type and no data, so this comes before the data check.
    assert key.index("return slot.type;") < key.index("slot.data == nullptr")
    # A tracked slot must also be untracked when its wrapper is freed.
    untrack = _body(registry, "void BPy_rna_node_liveness_untrack(PointerRNA *slot)")
    assert "!is_ownerless_operator_properties(*slot)" in untrack or "slot->" not in untrack
    free = _body(_read(SRC / "python/intern/bpy_rna.cc"), "void BPY_free_srna_pytype(StructRNA *srna)")
    assert free.index("BPy_rna_node_liveness_release(srna);") < free.index("RNA_struct_py_type_get(srna)")
