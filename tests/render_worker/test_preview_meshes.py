# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Preview input checks run on the worker's disposable mesh datablocks."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from mixar.modules.common.render_worker import worker_jobs


class Elements(list):
    def foreach_get(self, prop, dest):
        # Blender writes the raw ints, whatever the buffer's signedness.
        dest.view(np.intc)[:] = [getattr(item, prop) for item in self]


class Mesh:
    """Blender's mesh as the guard reads it; hashable like an ID."""

    def __init__(self, indices, offsets):
        self.vertices = range(4)
        self.polygons = Elements(SimpleNamespace(loop_start=a, loop_total=b - a)
                                 for a, b in zip(offsets, offsets[1:]))
        self.loops = Elements(SimpleNamespace(vertex_index=i) for i in indices)
        self.attributes = {".corner_vert": SimpleNamespace(data=Mesh.Values(self.loops))}
        self.validate = Mock()

    class Values:
        def __init__(self, loops):
            self.loops = loops

        def foreach_get(self, prop, dest):
            assert prop == "value" and dest.dtype == np.intc
            dest[:] = [loop.vertex_index for loop in self.loops]


class Obj:
    def __init__(self, data=None, instance=None):
        self.type = "MESH" if data is not None else "EMPTY"
        self.data = data
        self.instance_type = "COLLECTION" if instance is not None else "NONE"
        self.instance_collection = instance


def scene_of(*meshes):
    return SimpleNamespace(objects=[Obj(m) for m in meshes])


class PreviewMeshes(unittest.TestCase):
    def test_safe_inputs_skip_full_validation(self):
        meshes = [Mesh([], [0]), Mesh([0, 1, 2, 3], [0, 4]), Mesh([0, 1, 2] * 2, [0, 3, 6])]
        self.assertEqual(worker_jobs._repair_preview_meshes(scene_of(*meshes)), 0)
        for item in meshes:
            item.validate.assert_not_called()

    def test_bad_corner_repaired_and_rechecked(self):
        for index in (-1, 4, 2_000_000_000):
            item = Mesh([0, 1, index], [0, 3])
            item.validate.side_effect = lambda **kw: setattr(item.loops[-1], "vertex_index", 2)
            self.assertEqual(worker_jobs._repair_preview_meshes(scene_of(item)), 1)
            item.validate.assert_called_once_with()

    def test_unrepaired_offsets_stop_the_preview(self):
        for offsets in ([1, 6], [0, 3, 7], [0, 0, 6], [0, 2, 6], [0, 9, 6], [0, -1, 6]):
            item = Mesh([0, 1, 2, 0, 2, 3], offsets)
            with self.assertRaisesRegex(RuntimeError, "invalid_mesh_topology"):
                worker_jobs._repair_preview_meshes(scene_of(item))
            item.validate.assert_called_once()

    def test_only_the_previewed_scenes_meshes_are_read(self):
        shown, shared, instanced = Mesh([0, 1, 2], [0, 3]), Mesh([0, 1, 2], [0, 3]), Mesh([0, 1, 2], [0, 3])
        # Another scene's mesh and an orphan are corrupt and unrepairable: never read.
        elsewhere, orphan = Mesh([0, 1, 9], [0, 3]), Mesh([0, 1, 9], [0, 3])
        nested = SimpleNamespace(all_objects=[Obj(instanced), Obj(shared)])
        assets = SimpleNamespace(all_objects=[Obj(shared), Obj(instance=nested)])
        scene = SimpleNamespace(objects=[Obj(shown), Obj(shared), Obj(instance=assets), Obj(instance=assets)])
        rendered = worker_jobs._rendered_meshes(scene)
        # Once per datablock, however many objects and instances use it.
        self.assertEqual((len(rendered), set(rendered)), (3, {shown, shared, instanced}))
        self.assertEqual(worker_jobs._repair_preview_meshes(scene), 0)
        for item in (elsewhere, orphan):
            item.validate.assert_not_called()

    def test_unrepairable_topology_is_its_own_error(self):
        from mixar.modules.space_mixie_chat.core import preview_render as pr
        with patch.object(worker_jobs, "bpy", app=SimpleNamespace(background=True)), \
                patch.object(worker_jobs, "_repair_preview_meshes",
                             side_effect=RuntimeError("invalid_mesh_topology")), \
                patch.object(pr, "_render_info", return_value={"engine": "CYCLES"}):
            result = worker_jobs.render_preview(None, SimpleNamespace(), None, key="k")
        self.assertEqual((result["status"], result["error"]), ("failed", "invalid_mesh_topology"))
