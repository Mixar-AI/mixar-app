# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pin #2227 to the upstream conversion and pool layout. See tests/qa/bmesh_reservation_e2e.py."""

from pathlib import Path
import re

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src/source/blender"
POOL = "blenlib/intern/BLI_mempool.cc"
PYTHON = "python/bmesh/bmesh_py_types.cc"
SEPARATE = "editors/mesh/editmesh_tools.cc"


@pytest.mark.parametrize("name", [POOL, PYTHON, SEPARATE])
def test_upstream_unchanged_outside_reservation(name):
    checkout = ROOT / "upstream"
    # The submodule is normally only populated in the main checkout.
    if (ROOT / ".git").is_file():
        gitdir = (ROOT / ".git").read_text().split("gitdir: ", 1)[1].strip()
        checkout = (ROOT / gitdir).resolve().parents[2] / "upstream"
    upstream = checkout / "source/blender" / name
    if not upstream.is_file():
        pytest.skip("Upstream submodule not initialized")
    text = (SRC / name).read_text()
    text = text.replace(" * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited\n", "")
    original, count = re.subn(
        r"/\* MIXAR-2227 begin \*/\n.*?/\* MIXAR-2227 end \*/\n", "", text, flags=re.S
    )
    assert count == 2
    expected = upstream.read_text()
    if name == SEPARATE:
        # The separate operator also batches duplicate links. Keep the conversion
        # and reservation site pinned, including the error handling immediately after it.
        includes = ("ED_mesh_edit_users.hh", "BKE_object_removal.hh", "BKE_id_insert_batch.hh",
                    "BKE_collection_sync_batch.hh", "BLI_memory_utils.hh",
                    "BKE_material_users.hh", "BKE_anim_data.hh", "DNA_anim_types.h", "DNA_action_types.h")
        for header in includes:
            original = original.replace(f'#include "{header}"\n', '')
        for left, right in (("  MESH_SEPARATE_LOOSE = 2,", "    /* object mode separate */"),
                            ("      BM_mesh_bm_from_me(bm_old, mesh, &from_mesh_params);",
                             "  if (changed_multi) {")):
            def outside_batch(code):
                start = code.index(left) + len(left)
                return code[:start] + code[code.index(right, start):]

            original = outside_batch(original)
            expected = outside_batch(expected)
    assert original == expected


def test_prepare_never_publishes_partial_pool_capacity():
    text = (SRC / POOL).read_text()
    prepare = text.split("bool MempoolReservation::prepare")[1].split("void MempoolReservation::commit")[0]
    assert "mempool_chunk_add(" not in prepare
    assert prepare.index("if (!chunk)") < prepare.index("chunk->next")
    header = (SRC / "bmesh/bmesh_conversion_reserve.hh").read_text()
    assert header.count(".prepare(") == header.count(".commit()") == 4
    assert header.rindex(".prepare(") < header.index(".commit()")


def test_failure_returns_before_conversion():
    python = (SRC / PYTHON).read_text().split("static PyObject *bpy_bmesh_from_mesh(")[1]
    assert python.index("BM_mesh_conversion_reserve") < python.index("return PyErr_NoMemory()")
    assert python.index("return PyErr_NoMemory()") < python.index("BM_mesh_bm_from_me(")
    separate = (SRC / SEPARATE).read_text().split("/* object mode separate */")[1]
    error = separate.split("BM_mesh_conversion_reserve")[1].split("BM_mesh_bm_from_me(")[0]
    assert error.index("BM_mesh_free(bm_old)") < error.index("RPT_ERROR") < error.index("break;")
