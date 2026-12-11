# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pins the MIXAR-2232 node / socket wrapper liveness overlays (mixar-backend#2232).

Python RNA wrappers of nodes and node sockets — struct wrappers (`bsdf`, `sock`),
property / collection wrappers (`bsdf.inputs`), and array wrappers (`sock.default_value`) —
hold raw `bNode *` / `bNodeSocket *` pointers in `PointerRNA::data`. Upstream's
`Nodes.remove()` only invalidates the single wrapper passed to it; every other wrapper
of that node or its sockets stayed dangling and read or wrote freed memory. The fix:

- `blenkernel/intern/node.cc`: upstream plus `MIXAR-2232` hunks that tell a release
  listener the address of every `bNode` and `bNodeSocket` just before it is freed
  (`BKE_node_mixar.hh`).
- `python/intern/bpy_rna_node_liveness.{hh,cc}`: the listener; it clears `type`, `data`,
  and `owner_id` on every tracked `PointerRNA` slot holding that address so upstream's
  existing validity checks raise `ReferenceError`. The same registry tracks every wrapper
  of ID-owned data since MIXAR-2205 (`tests/test_id_liveness_overlay.py`).
- `python/intern/bpy_rna.cc`: struct, property, and array wrappers are tracked in their
  `tp_init` (after untracking any pointer a re-run `__init__` overwrites), untracked in
  `tp_dealloc`, and the listener is installed in `BPY_rna_init`.

The running-app proof is the QA harness scenario `node_socket_stale_e2e`.
Delete the overlays once upstream invalidates node/socket wrappers.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src/source/blender"
MIXAR_SPDX = " * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited\n"
MARKED = re.compile(r"[ \t]*/\* MIXAR-2232 begin \*/\n.*?[ \t]*/\* MIXAR-2232 end \*/\n\n?", re.S)
TAGGED = re.compile(r"^[^\n]*/\* MIXAR-2232 \*/\n", re.M)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _upstream(rel: str):
    for base in (ROOT / "upstream", ROOT.parents[1] / "upstream"):
        path = base / "source/blender" / rel
        if path.exists():
            return _read(path)
    return None


def _strip(text: str) -> str:
    return TAGGED.sub("", MARKED.sub("", text.replace(MIXAR_SPDX, "", 1)))


def _body(text: str, signature: str) -> str:
    """The body of the definition (not a forward declaration) starting with `signature`."""
    start = 0
    while True:
        start = text.index(signature, start)
        head = text[start : start + 400]
        brace, semi = head.find("{"), head.find(";")
        if brace != -1 and (semi == -1 or brace < semi):
            return text[start : text.index("\n}\n", start)]
        start += len(signature)


def test_node_overlay_only_differs_from_upstream_in_marked_hunks():
    rel = "blenkernel/intern/node.cc"
    upstream = _upstream(rel)
    if upstream is None:
        pytest.skip("no upstream checkout")
    overlay = _read(SRC / rel)
    assert MIXAR_SPDX in overlay
    assert _strip(overlay) == upstream


def test_every_freed_node_and_socket_is_announced_before_deletion():
    text = _read(SRC / "blenkernel/intern/node.cc")
    notify = "node_mixar_notify_release("

    socket_free = _body(text, "static void node_socket_free(bNodeSocket *sock, const bool do_id_user)")
    notify_idx = socket_free.index(notify)
    for free_call in ("IDP_FreeProperty_ex", "node_socket_free_default_value", "MEM_delete"):
        assert notify_idx < socket_free.index(free_call), free_call

    node_free = _body(text, "void node_free_node(bNodeTree *ntree, bNode &node)")
    assert node_free.index(notify) < node_free.index("MEM_delete(&node);")


def test_listener_is_cheap_safe_and_untrack_uses_stored_key():
    text = _read(SRC / "python/intern/bpy_rna_node_liveness.cc")
    listener = _body(text, "void release_listener(const void *address)")
    assert listener.index("tracked_num.load(") < listener.index("std::scoped_lock")
    assert "address->" not in listener
    assert "invalidate()" not in listener
    assert "reset()" not in listener
    assert "slot->type = nullptr;" in listener
    assert "slot->data = nullptr;" in listener
    assert "slot->owner_id = nullptr;" in listener
    # `owner_id` is cleared last: untrack skips the lock only for a slot with a type and no
    # owner ID, which a tracked slot (owner ID set, or a node/socket type) must never show.
    assert listener.index("slot->data = nullptr;") < listener.index("slot->owner_id = nullptr;")
    assert listener.index("slot->type = nullptr;") < listener.index("slot->owner_id = nullptr;")
    assert "bke::node_mixar_release_listener_set(release_listener);" in text

    # Untrack finds the slot by its own address, never through the slot's (maybe cleared) fields.
    untrack = _body(text, "void BPy_rna_node_liveness_untrack(PointerRNA *slot)")
    assert "untrack_locked(reg, slot);" in untrack
    assert "slot->data" not in untrack
    unlink = _body(text, "void untrack_locked(Registry &reg, PointerRNA *slot)")
    assert "reg.by_slot.find(slot)" in unlink
    assert "slot->" not in unlink

    # Nodes and sockets are keyed by their own address, whatever ID owns them.
    key = _body(text, "const void *key_address(const PointerRNA &slot)")
    assert "is_node_or_socket_type(slot.type) ? slot.data : slot.owner_id" in key

    # Creating or freeing a wrapper of data no ID owns never takes the lock.
    track = _body(text, "void BPy_rna_node_liveness_track(PointerRNA *slot)")
    assert track.index("key_address(*slot)") < track.index("return;") < track.index("std::scoped_lock")
    fast = untrack[: untrack.index("std::scoped_lock")]
    assert "slot->owner_id == nullptr && slot->type != nullptr && !is_node_or_socket_type(" in fast


def test_bpy_rna_hooks_track_untrack_and_init():
    rna = _read(SRC / "python/intern/bpy_rna.cc")
    assert '#include "bpy_rna_node_liveness.hh" /* MIXAR-2232 */' in rna

    for sig, var in (
        ("static int pyrna_struct_init(", "self_struct"),
        ("static int pyrna_property_init(", "self_property"),
        ("static int pyrna_property_array_init(", "self_property"),
    ):
        body = _body(rna, sig)
        assign = f"{var}->ptr = *ptr;"
        track = f"BPy_rna_node_liveness_track(&{var}->ptr.value());"
        untrack = f"BPy_rna_node_liveness_untrack(&{var}->ptr.value());"
        # A re-run `__init__` drops the old pointer's entry before overwriting it.
        assert body.index(untrack) < body.index(assign) < body.index(track), sig

    for sig, var in (
        ("static void pyrna_struct_dealloc(", "self_struct"),
        ("static void pyrna_property_dealloc(", "self_property"),
    ):
        body = _body(rna, sig)
        untrack = f"BPy_rna_node_liveness_untrack(&{var}->ptr.value());"
        dtor = f"{var}->ptr.~optional();"
        assert body.index(untrack) < body.index(dtor), sig

    init_body = _body(rna, "void BPY_rna_init()")
    assert "BPy_rna_node_liveness_init();" in init_body


def test_new_sources_are_built():
    cmake = _read(SRC / "python/intern/CMakeLists.txt")
    assert "  bpy_rna_node_liveness.cc\n" in cmake
    assert "  bpy_rna_node_liveness.hh\n" in cmake


@pytest.mark.parametrize(
    "rel",
    [
        "blenkernel/BKE_node_mixar.hh",
        "python/intern/bpy_rna_node_liveness.hh",
        "python/intern/bpy_rna_node_liveness.cc",
    ],
)
def test_new_mixar_files_stay_under_500_lines(rel):
    assert len(_read(SRC / rel).splitlines()) <= 500, rel
