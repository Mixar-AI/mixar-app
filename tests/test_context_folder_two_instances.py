# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Two open Mixar windows share one attachment registry file.

Each process reads the file once, so writing back only what it knows deleted
the folders the other one had attached: after a restart they were unavailable.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from mixar.modules.context_folder.core.errors import ContextFolderError
from mixar.modules.context_folder.core.registry import FolderRegistry


@pytest.fixture
def folder(tmp_path):
    def make(name):
        path = tmp_path / name
        path.mkdir()
        return path
    return make


def test_attachments_of_both_instances_survive(tmp_path, folder):
    path = tmp_path / "config" / "context_folders.json"
    notes = tmp_path / "notes.txt"
    notes.write_text("x")
    old, first, second = folder("old"), folder("first"), folder("second")
    old_id = FolderRegistry(path).register(old)

    a, b = FolderRegistry(path), FolderRegistry(path)
    assert a.available(old_id) and b.available(old_id)  # both have read the file
    first_id = a.register(first)
    second_id = b.register(second)
    notes_id = a.register_file(notes)

    restarted = FolderRegistry(path)
    assert [restarted.resolve(i) for i in (old_id, first_id, second_id)] == [old, first, second]
    assert restarted.resolve_file(notes_id) == notes


def test_a_folder_the_other_instance_attached_keeps_its_id(tmp_path, folder):
    path = tmp_path / "context_folders.json"
    a, b = FolderRegistry(path), FolderRegistry(path)
    b.available("read the file now")
    shared = folder("shared")
    assert b.register(shared) == a.register(shared)


def test_a_project_saved_by_the_other_instance_finds_its_attachments(tmp_path, folder):
    path = tmp_path / "context_folders.json"
    notes = tmp_path / "notes.txt"
    notes.write_text("x")
    a, b = FolderRegistry(path), FolderRegistry(path)
    assert not a.available("unknown")  # has read the file
    shared = folder("shared")
    folder_id, file_id = b.register(shared), b.register_file(notes)

    assert a.resolve(folder_id) == shared
    another = FolderRegistry(path)
    another._folders, another._files = {}, {}  # read before anything was attached
    assert another.resolve_file(file_id) == notes
    another._folders, another._files = {}, {}
    another.publish_file_set("set", [("notes.txt", file_id)])
    assert [name for name, _path in another.resolve("set").members] == ["notes.txt"]


def test_a_failed_attachment_does_not_come_back(tmp_path, folder, monkeypatch):
    path = tmp_path / "context_folders.json"
    registry = FolderRegistry(path)
    kept_id = registry.register(folder("kept"))
    with monkeypatch.context() as patch:
        patch.setattr("os.replace", _refuse)
        with pytest.raises(ContextFolderError):
            registry.register(folder("refused"))
    registry.register(folder("later"))
    roots = {entry["root"] for entry in json.loads(path.read_text())["folders"].values()}
    assert roots == {str(tmp_path / "kept"), str(tmp_path / "later")}
    assert registry.available(kept_id)


def test_a_damaged_file_still_accepts_an_attachment(tmp_path, folder):
    path = tmp_path / "context_folders.json"
    registry = FolderRegistry(path)
    kept_id = registry.register(folder("kept"))
    path.write_text("{ not json")
    new_id = registry.register(folder("new"))
    restarted = FolderRegistry(path)
    assert restarted.available(kept_id) and restarted.available(new_id)


def _refuse(*_args):
    raise OSError("read-only")


def test_overlapping_writers_keep_both_ids(tmp_path, folder):
    """Hold two real, independent registries open before either writer starts."""
    root = Path(__file__).resolve().parents[1]
    path = tmp_path / "context_folders.json"
    directories = [folder("a"), folder("b")]
    program = """
import sys, time
sys.path.insert(0, "src/scripts")
import conftest  # install the Blender stubs in this fresh interpreter
from mixar.modules.context_folder.core.registry import FolderRegistry

class SlowDisk(FolderRegistry):
    def _save(self):
        time.sleep(0.25)  # widen the interval after reading the previous version
        super()._save()

registry = SlowDisk(sys.argv[1])
registry._load()
print("ready", flush=True)
input()
print(registry.register(sys.argv[2]))
"""
    writers = [subprocess.Popen(
        [sys.executable, "-c", program, str(path), str(directory)], cwd=root,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    ) for directory in directories]
    try:
        for writer in writers:
            assert writer.stdout.readline().strip() == "ready"
        for writer in writers:
            writer.stdin.write("go\n")
            writer.stdin.flush()
        ids = [writer.communicate(timeout=15)[0].strip() for writer in writers]
        assert all(writer.returncode == 0 for writer in writers)
    finally:
        for writer in writers:
            if writer.poll() is None:
                writer.kill()
                writer.wait()
    fresh = FolderRegistry(path)
    assert [fresh.resolve(key) for key in ids] == directories


def test_failed_refresh_never_overwrites_another_writers_data(tmp_path, folder, monkeypatch):
    path = tmp_path / "context_folders.json"
    a, b = FolderRegistry(path), FolderRegistry(path)
    a._load()
    key = b.register(folder("other"))
    new = folder("new")
    original = Path.open

    def deny_read(self, *args, **kwargs):
        if self == path:
            raise PermissionError("busy")
        return original(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", deny_read)
        with pytest.raises(ContextFolderError):
            a.register(new)
    assert FolderRegistry(path).available(key)
