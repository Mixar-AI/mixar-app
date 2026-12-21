# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise the bundled glTF resolver without Blender registration or a Windows host."""
import importlib.util
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch


LIBRARY = Path(__file__).resolve().parents[2] / 'src/scripts/addons_core/io_scene_gltf2/io/com/library.py'


class DracoLibraryTest(unittest.TestCase):
    def test_windows_draco_bridge(self):
        spec = importlib.util.spec_from_file_location('gltf_library', LIBRARY)
        library = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(library)
        library.sys = SimpleNamespace(platform='win32')

        for shared, leftover in (('mixar.shared', False), ('mixar.shared', True),
                                 ('blender.shared', False), ('', False)):
            with self.subTest(shared=shared, leftover=leftover), TemporaryDirectory() as directory:
                root = Path(directory)
                local = root / '5.3'
                local.mkdir()
                resources = {'SYSTEM_LIBS': '', 'LOCAL': str(local)}
                utils = SimpleNamespace(resource_path=resources.__getitem__)
                bridge = root / shared / 'bf_intern_draco_bridge.dll'
                bridge.parent.mkdir(exist_ok=True)
                bridge.touch()
                if leftover:
                    # A leftover Blender directory must not shadow the installed bridge.
                    (root / 'blender.shared').mkdir()

                with patch.dict(sys.modules, bpy=SimpleNamespace(utils=utils)):
                    args = ('bf_intern_draco_bridge', 'Draco')
                    self.assertEqual(library.dll_path(*args), bridge)
                    self.assertTrue(library.dll_exists(*args))
