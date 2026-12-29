# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

import sys
from types import SimpleNamespace as NS

import pytest
from mixar.modules.scene_graph.core import hierarchy, store, tools, watcher
from test_agent_undo_checkpoints import _mocked_bpy, executor_module  # noqa: F401


def obj(name, parent=None):
    return NS(name=name, type="MESH", parent=parent)


def scene(*objects, collections=(), uid=1):
    return NS(name="Scene", as_pointer=lambda: 1, session_uid=uid, objects=objects,
              collection=NS(children=collections))


@pytest.fixture(autouse=True)
def empty_registry():
    store.clear_registry()
    yield
    store.clear_registry()


def test_load_discards_the_view_even_if_the_file_reuses_scene_pointer_and_name():
    first = scene(obj("Old"))
    view = tools.get_view(first)
    assert tools.get_view(first) is view
    watcher._on_load()
    assert tools.run_tool(scene(obj("New")), "roots") == {"roots": ["New"]}


def test_replacing_a_scene_with_the_same_name_does_not_reuse_its_graph():
    tools.get_view(scene(obj("Deleted")))
    assert tools.run_tool(scene(obj("New"), uid=2), "roots") == {"roots": ["New"]}


def test_only_collections_in_the_queried_scene_count():
    shared = obj("Shared")
    local = NS(name="Local", objects=[shared], children=[], as_pointer=lambda: 1)
    other = NS(name="Other tab", objects=[shared], children=[], as_pointer=lambda: 2)
    first = scene(shared, collections=[other])
    current = scene(shared, collections=[local])
    current.as_pointer = lambda: 2
    assert tools.run_tool(first, "describe_object", {"object_name": "Shared"})["collection"] == "Other tab"

    def describe():
        return tools.run_tool(current, "describe_object", {"object_name": "Shared"})

    assert describe()["collection"] == "Local"
    local.name = "Renamed"
    watcher._on_depsgraph(current, NS(id_type_updated=lambda kind: kind == "COLLECTION"))
    assert describe()["collection"] == "Renamed"


def test_deep_parent_chain_without_recursion():
    nodes = [obj("Top")]
    for index in range(4000):
        nodes.append(obj(str(index), nodes[-1]))
    parent, meta = hierarchy.build_hierarchy(scene(*reversed(nodes)))
    assert parent["0"] == "Top"
    assert {node["root"] for node in meta.values()} == {"Top"}
    assert parent["Top"] is None


def test_external_parent_is_not_an_edge_and_refresh_drops_old_view():
    child = obj("Child", obj("External"))
    current = scene(child)
    assert tools.run_tool(current, "roots") == {"roots": ["Child"]}
    current.objects = (child, child.parent)
    store.mark_scene_dirty(current)
    assert tools.run_tool(current, "ancestors", {"object_name": "Child"})["ancestors"] == ["External"]


def test_malformed_cycle_is_cut_in_the_snapshot_only():
    a = obj("A")
    b = obj("B", a)
    a.parent = b
    current = scene(a, b)
    assert tools.run_tool(current, "roots") == {"roots": ["A"]}
    assert tools.run_tool(current, "descendants", {"object_name": "A"})["descendants"] == ["B"]
    assert a.parent is b


def test_parent_reads_are_linear_even_with_the_leaf_first():
    class CountingParents(dict):
        reads = 0

        def __getitem__(self, key):
            self.reads += 1
            return super().__getitem__(key)

    parents = CountingParents({str(i): str(i - 1) if i else None for i in reversed(range(1000))})
    assert set(hierarchy._roots(parents).values()) == {"0"}
    assert parents.reads <= 2 * len(parents)


@pytest.mark.parametrize("suffix", ["", "\nraise ValueError('partial')"])
def test_agent_edits_invalidate_hidden_and_shared_graphs(executor_module, monkeypatch, suffix):
    _mocked_bpy(monkeypatch, executor_module)
    monkeypatch.setitem(sys.modules, store.__name__, store)
    executor = executor_module.ScriptExecutor()
    hidden = scene(obj("Old"))
    shown = scene(obj("Old"))
    shown.as_pointer = lambda: 2
    before = [tools.get_view(s) for s in (hidden, shown)]
    assert executor.execute("x = 1", tool_name="scene_graph_query").success
    assert [tools.get_view(s) for s in (hidden, shown)] == before
    result = executor.execute("bpy.ops.mixar.probe()" + suffix, tool_name="execute_bpy_script")
    assert result.success == (not suffix)
    for graph_scene in (hidden, shown):
        assert store.get_scene_graph(graph_scene).dirty
        graph_scene.objects = [obj("New")]
        assert tools.run_tool(graph_scene, "roots") == {"roots": ["New"]}
