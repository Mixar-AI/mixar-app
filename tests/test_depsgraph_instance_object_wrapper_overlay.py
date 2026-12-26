# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pins `src/source/blender/depsgraph/intern/depsgraph_query_iter.cc`: upstream's file
plus the MIXAR-2307 fix and the separate sparse ID iterator.

`inst.object` of an instance is a temporary object: a shallow copy of the instanced
object that is refilled for every step of `depsgraph.object_instances`. The copy also
took `id.py_instance`, the instanced object's counted reference to its Python wrapper,
without owning it. While that wrapper was valid, `inst.object` was the instanced object
itself (its own `matrix_world`, not the instance's). Once a depsgraph update had
invalidated it (MIXAR-2205), every read dropped a reference that belonged to somebody
else, and Python later crashed in `_Py_Dealloc` (mixar-backend#2307, the inspection
preview's bounds pass). The overlay starts the copy without a wrapper.

Delete the overlay once upstream resets the field there."""

import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REL = "source/blender/depsgraph/intern/depsgraph_query_iter.cc"
OVERLAY = ROOT / "src" / REL
UPSTREAM_CANDIDATES = (Path(os.environ.get("MIXAR_UPSTREAM_DIR", ROOT / "upstream")) / REL,
                       ROOT.parents[1] / "upstream" / REL)
MIXAR_SPDX = " * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited\n"
MARKED = re.compile(r"[ \t]*/\* MIXAR-2307 begin \*/\n.*?[ \t]*/\* MIXAR-2307 end \*/\n", re.S)
COPY = "*r_temp_object = dna::shallow_copy(*dupli->ob);"
RESET = "r_temp_object->id.py_instance = nullptr;"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _temp_object_from_dupli(text: str) -> str:
    start = text.index("bool evil::DEG_iterator_temp_object_from_dupli(")
    return text[start : text.index("\n}\n", start)]


def test_the_temporary_object_starts_without_a_python_wrapper():
    body = _temp_object_from_dupli(_read(OVERLAY))
    assert body.count(RESET) == 1
    # Right after the copy: every return below, visible or not, leaves it reset.
    assert body.index(COPY) < body.index(RESET) < body.index("return false;")


def test_no_other_copy_of_an_instanced_object_is_made_here():
    # `transfer_from` copies one half of the iterator over the other. Python reads the
    # temporary object of a half only after `DEG_iterator_temp_object_from_dupli` refilled it.
    text = _read(OVERLAY)
    assert re.findall(r"dna::shallow_copy\(([^;]*)\);", text) == [
        "other.temp_dupli_object", "*dupli->ob"]
    assert text.count("data->next_object = &data->temp_dupli_object;") == 1


def test_the_overlay_is_upstream_plus_the_marked_block():
    upstream = next((p for p in UPSTREAM_CANDIDATES if p.exists()), None)
    if upstream is None:
        pytest.skip("no upstream checkout")
    up = _read(upstream)
    if "py_instance" in _temp_object_from_dupli(up):
        pytest.fail("the pin resets the wrapper itself: delete the depsgraph_query_iter.cc "
                    "overlay (mixar-backend#2307)")
    ov = _read(OVERLAY)
    assert MIXAR_SPDX in ov
    assert len(MARKED.findall(ov)) == 1
    # Reassemble and check the ID iterator, including its original linear step.
    sparse = re.compile(r"^[ \t]*/\* MIXAR sparse evaluation begin.*?"
                        r"/\* MIXAR sparse evaluation end \*/\n", re.S | re.M)
    ids = _read(OVERLAY.with_name("depsgraph_query_ids.inc")).split("*/\n\n", 1)[1]
    assert len(sparse.findall(ids)) == len(sparse.findall(ov)) == 2
    assert '#include "depsgraph_query_ids.inc"' in ov
    ids = sparse.sub("", ids, count=1)
    ids = sparse.sub("    ++data->id_node_index;\n", ids)
    ov = sparse.sub("", ov, count=1)
    ov = sparse.sub(lambda _: ids, ov)
    assert MARKED.sub("", ov.replace(MIXAR_SPDX, "", 1)) == up
