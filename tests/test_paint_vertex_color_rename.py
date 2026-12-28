# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Renaming a vertex colour layer renames its attribute and leaves the paint tree live.

``mp.halt_update`` holds back every layer update while the names change; a
rename that stops half way leaves it on.
"""

import sys
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest

# The paint package imports these; the root conftest does not stub them.
for _name in ("bpy_extras.image_utils", "bpy_extras.io_utils", "bpy.utils.previews"):
    sys.modules.setdefault(_name, MagicMock(name=_name))

from mixar.modules.paint.core.element import update_vcol  # noqa: E402
from mixar.modules.paint.core.layer import update_layers  # noqa: E402
from mixar.modules.paint.ui.utils import ui_handlers  # noqa: E402
from mixar.modules.paint.utils import blender_commons, blender_commons_image  # noqa: E402


class _Attributes(list):
    def get(self, name):
        return next((item for item in self if item.name == name), None)

    def __contains__(self, name):
        return self.get(name) is not None


@pytest.mark.parametrize("mode, visited", [
    ("OBJECT", ["SCULPT", "OBJECT"]), ("TEXTURE_PAINT", ["OBJECT", "TEXTURE_PAINT"])])
def test_rename(monkeypatch, mode, visited):
    fake = MagicMock()
    monkeypatch.setattr(blender_commons, "bpy", fake)
    monkeypatch.setattr(blender_commons_image, "bpy", fake)
    colors = _Attributes([NS(name="Vertex Color")])
    body = NS(name="Bottle", type="MESH", mode=mode, active_material=object())
    source = NS(attribute="Vertex Color")
    for name, stub in {
        "get_vertex_colors": lambda _obj: colors,
        "get_source_vcol_name": lambda node: node.attribute,
        "set_source_vcol_name": lambda node, name: setattr(node, "attribute", name),
        "get_all_objects_with_same_materials": lambda *_args: [body],
    }.items():
        monkeypatch.setattr(update_vcol, name, stub)
    group = NS(label="")
    layer = NS(type="VCOL", name="Dirt", masks=[], group_node="Group",
               path_from_id=lambda: "mp.layers[0]")
    mp = NS(halt_update=False, layers=[], id_data=NS(nodes={"Group": group}))

    update_layers.change_layer_name(mp, body, source, layer, [])

    assert (colors[0].name, source.attribute, group.label) == ("Dirt", "Dirt", "Dirt")
    assert mp.halt_update is False
    assert fake.context.view_layer.objects.active is body
    assert [call.kwargs["mode"] for call in fake.ops.object.mode_set.call_args_list] == visited


def test_a_project_saved_with_updates_off_works_again_once_opened(monkeypatch):
    trees = [NS(name="Paint", library=None, mp=NS(halt_update=True)),
             NS(name="Linked", library=object(), mp=NS(halt_update=True)),
             NS(name="Compositor", library=None)]
    monkeypatch.setattr(ui_handlers, "bpy", NS(data=NS(node_groups=trees), app=MagicMock()))
    monkeypatch.setattr(ui_handlers, "mark_ui_needs_update", lambda: None)
    monkeypatch.setattr(ui_handlers, "_restore_preferences", lambda _when: None)

    ui_handlers.on_load_post(None)

    assert trees[0].mp.halt_update is False
    assert trees[1].mp.halt_update is True  # another file owns it


def test_open_at_launch_repairs_the_file_before_the_first_ui_edit(monkeypatch):
    # The deferred UI batch can register after load_post has already fired.
    local = NS(name="Paint", library=None, mp=NS(halt_update=True))
    linked = NS(name="Library", library=object(), mp=NS(halt_update=True))
    handlers = NS(depsgraph_update_post=[], load_post=[], undo_post=[], redo_post=[])
    app = NS(handlers=handlers, timers=MagicMock())
    monkeypatch.setattr(ui_handlers, "bpy", NS(app=app, data=NS(node_groups=[local, linked])))
    monkeypatch.setattr(ui_handlers, "_restore_preferences", lambda _when: None)

    ui_handlers.register()

    assert not local.mp.halt_update
    assert linked.mp.halt_update
    # Registering again during a later operation must leave its temporary
    # update guard in place. Opening a different file still runs the repair.
    local.mp.halt_update = True
    ui_handlers.register()
    assert local.mp.halt_update
    assert handlers.load_post == [ui_handlers.on_load_post]
