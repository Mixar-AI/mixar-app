# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""stock Blender 5.3 --background --factory-startup --disable-autoexec
--python-exit-code 1 --python tests/qa/stock_snapshot_check.py -- QA_SCENARIO_OUT
"""
import hashlib
from pathlib import Path
import struct
import sys
import tempfile
import shutil


def screen_names(path):
    """Inspect actual SN blocks before any reader can sanitize the UI."""
    names = []
    with path.open("rb") as file:
        assert file.read(17).startswith(b"BLENDER17-01v")
        while True:
            code, _, _, length, _ = struct.unpack("<4siQqq", file.read(32))
            if code == b"ENDB":
                break
            assert length >= 0
            if code == b"SN\0\0":  # ID_SCRN in screen_blend_write
                # DNA_ID.h in 5.3 has five pointers before name.
                assert length >= 40 + 258
                file.seek(40, 1)
                name = file.read(258).split(b"\0")[0]
                assert name.startswith(b"SR")
                names.append(name[2:].decode("utf8"))
                length -= 40 + 258
            file.seek(length, 1)
    assert names
    return sorted(names)


def load(path, omitted):
    import bpy
    assert bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=True,
                                     use_scripts=False) == {'FINISHED'}
    data = bpy.data
    assert not set(omitted).intersection(data.screens.keys())
    a, b, c = [data.objects[n] for n in ('QA_A', 'QA_B', 'QA_Complex')]
    assert b.parent == a and b.location.x == 12.0 and b.data == a.data == c.data
    assert a.material_slots[0].material.name == 'QA_Override'
    assert b.material_slots[0].material.name == 'QA_Mat'
    assert b.name in data.scenes['QA_Tab'].objects
    assert c.modifiers['QA_Mod'].type == 'BEVEL' and c['value'] == 555
    if path.stem == "snapshot":
        assert c["authoring_state"] == 42
    for i in range(3072):
        obj = data.objects["QA_Range_%04d" % i]
        assert obj.parent == b and obj["qa_index"] == i
        assert (obj.data == a.data) == (i >= 512)
        assert obj.data.materials[0].name == "QA_Mat" and len(obj.data.vertices) == 3
        if i < 512:
            assert obj.data.attributes["QA_Number"].data[0].value == 7000 + i
            assert obj.data.vertices[0].co.x == float(1000 + i)
    return (sorted(data.screens.keys()), sorted(data.objects.keys()), sorted(data.scenes.keys()),
            sorted(data.workspaces.keys()), sorted(data.materials.keys()),
            [tuple(v.co) for v in a.data.vertices], [tuple(f.vertices) for f in a.data.polygons],
            hashlib.sha256(data.images['QA_Packed'].packed_file.data).hexdigest())


if __name__ == "__main__":
    root = Path(sys.argv[sys.argv.index("--") + 1])
    omitted = (root / "companions.txt").read_text(encoding="utf8").splitlines()
    assert omitted and not set(omitted).intersection(screen_names(root / "reference.mixar"))
    with tempfile.TemporaryDirectory() as directory:
        states = []
        for stem in ("reference", "snapshot"):
            # Only the extension changes. Stock Blender can reject .mixar in its file selector.
            target = Path(directory) / (stem + ".blend")
            shutil.copyfile(root / (stem + ".mixar"), target)
            states.append(load(target, omitted))
        assert states[0] == states[1], states
        print("Snapshot parity passed")
