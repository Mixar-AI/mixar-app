# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise native saves and checkpoint publication in a disposable running QA document."""
from contextlib import contextmanager
import ctypes
import hashlib
import os
from pathlib import Path
import tempfile

from windows_qa import harness


@contextmanager
def held(path):
    # The scenario process is distinct from the app. Permit reads and writes,
    # but deliberately withhold FILE_SHARE_DELETE until after the failed save.
    from ctypes.wintypes import BOOL, DWORD, HANDLE, LPCWSTR, LPVOID
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (LPCWSTR, DWORD, DWORD, LPVOID, DWORD, DWORD, HANDLE)
    create.restype = HANDLE
    close = kernel.CloseHandle
    close.argtypes, close.restype = (HANDLE,), BOOL
    handle = create(str(path), 0x80000000, 1 | 2, None, 3, 0, None)
    if handle == HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        if not close(handle):
            raise ctypes.WinError(ctypes.get_last_error())


PREPARE = ("from mixar.modules.agent_bubble.core.bubble_windows import prepare_file_read_window\n"
           "prepare_file_read_window()")
COMMON = """
import hashlib, struct
from pathlib import Path
from mixar.modules.session_recovery import runtime, snapshots
from mixar.modules.space_mixie_chat.core import checkpoint_store, turn_checkpoints
wm = bpy.context.window_manager
prefs = bpy.context.preferences.filepaths
def signature():
    objects = sorted(drv.main_window().scene.objects, key=lambda obj: obj.name)
    assert len(objects) == len(bpy.data.objects) == 10000
    digest = hashlib.sha256()
    for obj in objects:
        digest.update(obj.name.encode('utf-8'))
        digest.update(struct.pack('<9f', *obj.location, *obj.rotation_euler, *obj.scale))
    return [len(objects), digest.hexdigest()]
def change(value):
    bpy.data.objects['Probe00000'].location.x = value
def save(path):
    with bpy.context.temp_override(window=drv.main_window()):
        status = bpy.ops.wm.save_as_mainfile(filepath=str(path), check_existing=False, thumbnail=False)
    assert status == {'FINISHED'} and Path(bpy.data.filepath) == path and path.stat().st_size
"""

BUILD = """
prefs.save_version = 0
prefs.use_auto_save_temporary_files = False
prefs.temporary_directory = str(root)
assert Path(runtime.tempdir_base()).resolve() == root
mesh = bpy.data.meshes.new('Triangle')
mesh.from_pydata([(0,0,0), (1,0,0), (0,1,0)], [], [(0,1,2)])
group = bpy.data.collections.new('Probes')
for i in range(10000):
    obj = bpy.data.objects.new(f'Probe{i:05}', mesh)
    obj.location = (i % 100, i // 100, i % 7)
    obj.rotation_euler.z = (i % 32) / 32
    obj.scale.x = 1 + (i % 3) / 4
    group.objects.link(obj)
drv.main_window().scene.collection.children.link(group)
change(1)
drv.main_window().view_layer.update()
result = signature()
save(main)
"""

OVERLAP = """
from unittest.mock import patch
# Keep both index publication and retention inside the disposable directory.
with patch.object(checkpoint_store, 'checkpoints_root', lambda: str(root)), \\
     patch.object(turn_checkpoints, 'checkpoints_root', lambda: str(root)):
    with bpy.context.temp_override(window=drv.main_window()):
        receipt = turn_checkpoints.capture(bpy.context.scene, 'QA', session_id='overlap')
    try:
        assert receipt and receipt.get('_pending')
        change(3)
        ticket = snapshots._queue[-1].ticket
        assert wm.mixar_snapshot_poll(ticket) == 0, 'writer already finished before Save'
        save(main)
    finally:
        snapshots.drain()
    row = checkpoint_store.get_checkpoint('overlap', receipt['id'])
    path = Path(checkpoint_store._file_path(row))
    assert path.parent == root / 'overlap' and path.stat().st_size == row['bytes']
    result = [str(path), signature()]
"""

LOCKED = """
change(4)
try:
    save(main)
except RuntimeError as exc:
    msg = bpy.app.translations.pgettext_rpt('Cannot save mixar file, path "%s" is not writable')
    assert msg % main in str(exc) or 'Cannot change old file' in str(exc), str(exc)
else:
    raise AssertionError('save succeeded without delete sharing')
"""

AUTOSAVE = """
path = Path(runtime.native_autosave_path())
assert path.parent.resolve() == root and not path.exists()
with bpy.context.temp_override(window=drv.main_window()):
    assert bpy.ops.wm.save_auto_save(wait=False) == {'FINISHED'}
    change(7)
    assert bpy.ops.wm.save_auto_save(wait=True) == {'FINISHED'}
assert path.stat().st_size
result = [str(path), signature()]
"""


def exercise(qa, root):
    main = root / "scene.mixar"
    prefix = f"root = Path({str(root)!r})\nmain = root / 'scene.mixar'\n"

    def evaluate(script):
        return qa.eval(COMMON + prefix + script)

    def reopen(path, expected):
        # Allow a main-loop tick between companion teardown and file load.
        qa.eval(PREPARE)
        actual = evaluate(f"""
with bpy.context.temp_override(window=drv.main_window()):
    assert bpy.ops.wm.open_mainfile(filepath={str(path)!r}, load_ui=False, use_scripts=False) == {{'FINISHED'}}
result = signature()
""")
        assert actual == expected, (path, expected, actual)

    first = evaluate(BUILD)
    reopen(main, first)
    second = evaluate("change(2)\nresult = signature()\nsave(main)")
    assert first != second
    reopen(main, second)
    snapshot, third = evaluate(OVERLAP)
    assert second != third
    reopen(snapshot, second)
    reopen(main, third)
    print("PASS save, overwrite and concurrent checkpoint")
    if os.name == "nt":
        before = hashlib.sha256(main.read_bytes()).digest()
        entries = set(root.iterdir())
        with held(main):
            evaluate(LOCKED)
            assert hashlib.sha256(main.read_bytes()).digest() == before
            assert set(root.iterdir()) == entries, "leftover save file"
        reopen(main, third)
        print("PASS denied replacement, original intact")
    else:
        print("SKIP held handle requires Windows delete sharing")
    long_path = root / ("a" * max(1, 212 - len(str(root))) + ".mixar")
    for index, path in enumerate((root / "東京 café scene.mixar", long_path), 5):
        expected = evaluate(f"change({index})\nresult = signature()\nsave(Path({str(path)!r}))")
        reopen(path, expected)
    print("PASS Unicode, spaces and long path", len(str(long_path)))
    reopen(main, third)
    auto, expected = evaluate(AUTOSAVE)
    reopen(auto, expected)
    assert not [p for p in root.rglob("*") if p.name.endswith(("@", ".part", ".tmp"))]
    print("PASS autosave and immediate wait", *expected)


def main():
    if not __debug__:
        raise RuntimeError("Enable assertions")
    qa = harness()
    old = qa.eval(COMMON + """
if not __debug__ or bpy.data.filepath or bpy.data.is_dirty:
    raise RuntimeError('fresh QA document with assertions enabled required')
result = [prefs.temporary_directory, prefs.save_version, prefs.use_auto_save_temporary_files]
""")
    qa.eval(PREPARE)
    with tempfile.TemporaryDirectory(prefix="snapshot-") as tmp:
        try:
            qa.eval("""with bpy.context.temp_override(window=drv.main_window()):
    assert bpy.ops.wm.read_homefile(use_empty=True, use_factory_startup=True) == {'FINISHED'}""")
            exercise(qa, Path(tmp).resolve())
        finally:
            qa.eval(COMMON + f"""
prefs.temporary_directory, prefs.save_version, prefs.use_auto_save_temporary_files = {old!r}
{PREPARE}
""")
            qa.eval("""with bpy.context.temp_override(window=drv.main_window()):
    assert bpy.ops.wm.read_homefile(use_factory_startup=True) == {'FINISHED'}""")


if __name__ == "__main__":
    main()
