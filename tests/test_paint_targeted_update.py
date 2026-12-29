# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""A ViewLayer.update() need not target the layer displayed in the window."""

from types import SimpleNamespace
from unittest.mock import Mock, PropertyMock, patch

from mixar.modules.paint.ui.utils import ui_handlers as ui


def test_targeted_update_tracks_graph_without_querying_screen():
    screen = Mock()
    lookup = PropertyMock(return_value=SimpleNamespace(name="Other", material_slots=[]))
    type(screen).active_object = lookup
    redraw = Mock()
    timers = Mock()
    timers.is_registered.return_value = False
    with patch.multiple(
        ui, bpy=SimpleNamespace(context=screen, app=SimpleNamespace(timers=timers)), _prev_active_object_name="",
        _prev_material_slots_count=0, _needs_update=False, _tag_texture_sets_redraw=redraw,
    ):
        _check_updates(redraw)
        lookup.assert_not_called()
        timers.register.assert_called_with(ui._ui_update_timer, first_interval=0.01)


def _check_updates(redraw):
    mesh = SimpleNamespace(name="Mesh", material_slots=[])
    objects = SimpleNamespace(active=mesh)
    graph = SimpleNamespace(view_layer=SimpleNamespace(objects=objects))

    def update():
        ui.on_depsgraph_update_post_targeted(None, graph)

    update()
    assert ui._prev_active_object_name == mesh.name
    assert ui._needs_update
    update()
    redraw.assert_called_once_with()

    mesh.material_slots.append(None)
    update()
    assert ui._prev_material_slots_count == 1
    assert redraw.call_count == 2

    ui.on_depsgraph_update_post_targeted(None, SimpleNamespace(view_layer=None))
    assert ui._prev_active_object_name == mesh.name
    assert redraw.call_count == 2

    objects.active = None
    update()
    assert (ui._prev_active_object_name, ui._prev_material_slots_count) == ("", 0)
    assert redraw.call_count == 3
