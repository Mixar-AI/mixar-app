# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Paint refresh uses the supplied view layer when a timer lacks area context."""
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace as NS


def test_timer_context_fallback_and_explicit_no_selection(monkeypatch):
    node = NS(type='GROUP', node_tree=NS(mp=object()))
    obj = NS(active_material=NS(use_nodes=True, node_tree=NS(nodes=[node])))
    monkeypatch.setitem(sys.modules, 'bpy', NS(context=NS(active_object=None)))
    path = Path(__file__).parents[1]/'src/scripts/mixar/modules/paint/ui/utils/ui_refresh.py'
    spec = importlib.util.spec_from_file_location('_paint_timer_refresh_test', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    timer_context = NS(view_layer=NS(objects=NS(active=obj)))
    assert module.get_active_mixar_node(timer_context) is node
    assert module.get_active_mixar_node(NS()) is None
    assert module.get_active_mixar_node() is None
    timer_context.active_object = None
    assert module.get_active_mixar_node(timer_context) is None
