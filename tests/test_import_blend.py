# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

import runpy
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from mixar.bootstrap import workflow_module


SCRIPTS = Path(__file__).resolve().parents[1] / "src/scripts"


class Block:
    mode = "OBJECT"
    is_editable = True
    library = source_library = None
    users = 1
    use_fake_user = False
    driver_targets = ()
    is_missing = hide_viewport = hide_select = selected = False

    def __init__(self, id_type, **fields):
        self.session_uid = id(self)
        self.id_type = id_type
        self.__dict__.update(fields)
        if id_type == "SCENE":
            self.view_layers = [view_layer(self.collection)]

    def hide_get(self, *, view_layer):
        return self in view_layer.hidden

    def hide_set(self, hide, *, view_layer):
        if hide:
            view_layer.hidden.add(self)
        else:
            view_layer.hidden.discard(self)

    def select_set(self, selected, *, view_layer=None):
        self.selected = selected

    def user_remap(self, replacement):
        for target in self.driver_targets:
            target.id = replacement
        if self.use_fake_user:
            replacement.use_fake_user = True


class Links(list):
    def link(self, block):
        assert block not in self
        self.append(block)


class Collection(Block):
    def __init__(self, *objects, children=(), **fields):
        super().__init__("COLLECTION", objects=Links(objects), children=Links(children), **fields)

    @property
    def all_objects(self):
        return [*self.objects, *(obj for child in self.children for obj in child.all_objects)]


class LayerCollection:
    hide_viewport = holdout = indirect_only = _exclude = False

    @property
    def exclude(self):
        return self._exclude

    @exclude.setter
    def exclude(self, value):
        self._exclude = value
        if value:
            self.hidden.difference_update(self.collection.objects)
        for child in self.children:
            child.exclude = value

    def __init__(self, collection, hidden):
        self.collection = collection
        self.hidden = hidden
        self._children = {}

    @property
    def children(self):
        for child in self.collection.children:
            self._children.setdefault(child, LayerCollection(child, self.hidden))
        return list(self._children.values())

    def bases(self):
        if not self.exclude:
            yield from self.collection.objects
        for child in self.children:
            yield from child.bases()


def view_layer(root):
    layer = LayerCollection(root, set())

    class LayerObjects:
        def __iter__(self):
            return layer.bases()

    return SimpleNamespace(layer_collection=layer, hidden=layer.hidden, objects=LayerObjects())


class Context:
    def __init__(self, scene, active):
        self.area = SimpleNamespace(type='TOPBAR')
        self.viewport = SimpleNamespace(type='VIEW_3D', filtered=set())
        self.screen = SimpleNamespace(areas=[self.viewport])
        self.window_manager = SimpleNamespace(windows=[SimpleNamespace(modal_operators={})])
        self.scene = scene
        self.view_layer = scene.view_layers[0]
        self.view_layer.objects.active = active

    @contextmanager
    def temp_override(self, *, area):
        previous, self.area = self.area, area
        try:
            yield
        finally:
            self.area = previous

    @property
    def selectable_objects(self):
        def visible(layer):
            if not (layer.exclude or layer.hide_viewport or layer.collection.hide_viewport):
                yield from (obj for obj in layer.collection.objects if not obj.hide_viewport
                            and not obj.hide_select and obj not in self.view_layer.hidden)
                for child in layer.children:
                    yield from visible(child)

        blocked = self.area.filtered if self.area is self.viewport else ()
        return [obj for obj in visible(self.view_layer.layer_collection) if obj not in blocked]

    @property
    def selected_objects(self):
        return [obj for obj in self.selectable_objects if obj.selected]


@pytest.fixture
def project(monkeypatch):
    bpy = MagicMock()
    bpy.types.Header = bpy.types.Menu = bpy.types.Panel = object
    bpy.types.Operator = SimpleNamespace
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    monkeypatch.setitem(sys.modules, "bpy.types", bpy.types)
    monkeypatch.setitem(sys.modules, "bpy.app.translations", bpy.app.translations)
    monkeypatch.setitem(sys.modules, "bpy_extras.io_utils", SimpleNamespace(ImportHelper=object))

    topbar = runpy.run_path(str(SCRIPTS / "startup/bl_ui/space_topbar.py"))

    def menu_action(menu, label):
        layout = MagicMock()
        topbar[menu].draw(SimpleNamespace(layout=layout), bpy.context)
        return next(call.args[0] for call in layout.operator.call_args_list
                    if call.kwargs.get("text") == label)

    assert menu_action("TOPBAR_MT_file", "Open...") == "wm.open_mainfile"
    action = menu_action("TOPBAR_MT_file_import", "Blend (.blend)")
    module = runpy.run_path(str(SCRIPTS / "mixar/modules/workflow/ui/operators/import_blend.py"))
    operator = next(cls for cls in module["classes"] if cls.bl_idname == action)
    assert "UNDO" in operator.bl_options

    room = Block("OBJECT", selected=True)
    world = Block("WORLD")
    scene = Block("SCENE", collection=Collection(room), world=world,
                  frame_current=17, mixie_chat_messages=["Keep me"])
    context = Context(scene, room)
    bpy.data.filepath = "My Room.mixar"
    users = {scene: set(), room: {scene}, scene.world: {scene}, Block("IMAGE"): set()}

    def user_map():
        for member in [*scene.collection.children, *scene.collection.objects]:
            if member in users:
                users[member].add(scene)
        return users.copy()

    bpy.data.user_map.side_effect = user_map
    bpy.ops.wm.append.poll.return_value = True
    handlers = bpy.app.handlers
    handlers.blend_import_pre = []
    handlers.blend_import_post = []
    chair = Block("OBJECT")
    source = Block("SCENE", collection=Collection(chair))
    project = SimpleNamespace(data=bpy.data, users=users, context=context, room=room, chair=chair,
                              handlers=handlers, append=bpy.ops.wm.append, libraries=[],
                              scenes={"Kit": source}, added={source: set(), chair: {source}})

    @contextmanager
    def load(path, *, link=False, recursive=False):
        assert not link and recursive
        target = SimpleNamespace(scenes=[], objects=[])
        yield SimpleNamespace(scenes=list(project.scenes), libraries=project.libraries), target
        assert not target.objects
        ctx = SimpleNamespace(as_pointer=lambda: 42, import_items=[])
        for callback in handlers.blend_import_pre:
            callback(ctx)
        if target.scenes:
            target.scenes = [project.scenes[name] for name in target.scenes]
            users.update(project.added)
            ctx.import_items = [SimpleNamespace(id=b, source_library=b.source_library) for b in project.added]
        for callback in handlers.blend_import_post:
            callback(ctx)

    bpy.data.libraries.load.side_effect = load

    def remove(ids):
        for block in ids:
            for target in block.driver_targets:
                if target.id is block:
                    target.id = None
            if block.id_type == "COLLECTION":
                for obj in block.objects:
                    obj.users -= 1
            del users[block]

    bpy.data.batch_remove.side_effect = remove
    project.op = operator(filepath="Furniture.blend", report=MagicMock())
    yield project
    bpy.ops.wm.open_mainfile.assert_not_called()
    assert context.scene is scene and bpy.data.filepath == "My Room.mixar"
    assert scene.world is world and scene.frame_current == 17
    assert scene.mixie_chat_messages == ["Keep me"]


def test_import_preserves_scene_membership_and_discards_scene_only_data(project):
    before = set(project.users)
    scene = project.context.scene
    chair = Block("OBJECT")
    cutter = Block("OBJECT", hide_viewport=True, hide_select=True)
    shapes = Collection(Block("OBJECT"), hide_viewport=True)
    furniture = Collection(chair, cutter, children=[shapes])
    parts = Collection(Block("OBJECT"))
    instance = Block("OBJECT", instance_collection=parts)
    board = Block("IMAGE", use_fake_user=True)
    first = Block("SCENE", collection=Collection(instance, children=[furniture]),
                  mixie_chat_messages=["Private"], mixie_moodboard_images=[board])
    lamp = Block("OBJECT")
    second = Block("SCENE", collection=Collection(instance, lamp, children=[furniture]))
    chair.driver = SimpleNamespace(id=first)
    lamp.driver = SimpleNamespace(id=second)
    first.driver_targets = [chair.driver]
    second.driver_targets = [lamp.driver]
    first.use_fake_user = True
    texture = Block("IMAGE")
    compositor = Block("NODETREE")
    project.scenes = {"A": first, "B": second}
    project.added = {
        first: {chair}, second: {lamp}, furniture: {first, second}, instance: {first, second},
        lamp: {second}, board: {first}, Block("LIBRARY"): set(),
        chair: {furniture}, cutter: {furniture}, shapes: {furniture}, shapes.objects[0]: {shapes},
        parts: {instance}, parts.objects[0]: {parts}, texture: {chair, compositor},
        Block("WORLD"): {first}, compositor: {second}, Block("IMAGE"): {compositor},
    }

    assert project.op.execute(project.context) == {"FINISHED"}
    assert scene.collection.children == [furniture]
    assert scene.collection.objects == [project.room, instance, lamp]
    assert furniture.objects == [chair, cutter]
    assert furniture.children == [shapes] and shapes.hide_viewport
    assert cutter.hide_viewport and cutter.hide_select
    assert instance.instance_collection is parts
    assert chair.driver.id is lamp.driver.id is scene
    assert not scene.use_fake_user
    assert set(project.users) == before | {
        furniture, chair, cutter, shapes, shapes.objects[0], instance, lamp, parts, parts.objects[0], texture,
    }
    assert set(project.context.selected_objects) == {chair, instance, lamp}
    assert project.context.view_layer.objects.active in {chair, instance, lamp}


def test_import_preserves_eyes_and_exclusions_by_layer_path(project):
    context = project.context
    existing = Collection(Block("OBJECT"), name="Cutters")
    context.scene.collection.children.link(existing)
    context.view_layer.layer_collection.children[0].hide_viewport = True
    context.scene.view_layers.append(view_layer(context.scene.collection))
    context.scene.view_layers[1].hidden.add(project.room)
    direct, cutter, old, chair = (Block("OBJECT") for _ in range(4))
    shared = Collection(chair)
    cutters = Collection(cutter, children=[shared], name="Cutters.001")
    archive = Collection(old)
    source = Block("SCENE", collection=Collection(direct, children=[cutters, archive, shared]))
    source.view_layers.append(view_layer(source.collection))
    first = source.view_layers[0]
    first.hidden.add(direct)
    tools = first.layer_collection.children[0]
    tools.hide_viewport = True
    tools.children[0].exclude = True
    source.view_layers[1].hidden.add(chair)
    second = Block("SCENE", collection=Collection(direct, children=[archive]))
    second.view_layers[0].layer_collection.children[0].exclude = True

    project.scenes = {"Furniture": source, "Versions": second}
    project.added = {
        source: set(), second: set(), direct: {source, second}, cutters: {source}, cutter: {cutters},
        archive: {source, second}, old: {archive}, shared: {source, cutters}, chair: {shared},
    }
    assert project.op.execute(context) == {"FINISHED"}
    for layer in context.scene.view_layers:
        host, tools, versions, display = layer.layer_collection.children
        assert host.hide_viewport == (layer is context.view_layer)
        assert (project.room in layer.hidden) == (layer is not context.view_layer)
        assert direct in layer.hidden and not direct.hide_viewport
        assert tools.hide_viewport and not cutters.hide_viewport
        assert versions.exclude and tools.children[0].exclude and not display.exclude
    assert context.selected_objects == [chair] and context.view_layer.objects.active is chair
    assert not any(obj.selected for obj in (direct, cutter, old))


def test_save_keeps_off_scene_targets_without_pinning_other_objects(project):
    existing = Block("OBJECT", users=0)
    project.users[existing] = set()
    target = Block("OBJECT", users=0)
    parent = Block("OBJECT", users=0, constraint_target=target)
    cutter = Block("OBJECT")
    chair = Block("OBJECT", parent=parent, boolean_target=cutter)
    temporary = Collection(cutter)
    source = Block("SCENE", collection=Collection(chair))

    project.scenes = {"A": source}
    project.added = {
        source: set(), chair: {source}, parent: {chair}, target: {parent},
        temporary: {source}, cutter: {chair, temporary},
    }
    assert project.op.execute(project.context) == {"FINISHED"}
    assert project.context.scene.collection.all_objects == [project.room, chair]
    saved = {block for block in project.users if block.users or block.use_fake_user}
    assert {chair, chair.parent, chair.parent.constraint_target, chair.boolean_target} <= saved
    assert existing not in saved and temporary not in saved
    assert not chair.use_fake_user and not project.room.use_fake_user


@pytest.mark.parametrize("case, level", [("empty", "WARNING"), ("unreadable", "ERROR"), ("partial", "ERROR")])
def test_failed_import_preserves_document_and_selection(project, case, level):
    before = set(project.users)

    if case == "unreadable":
        project.data.libraries.load.side_effect = OSError("Cannot open file")
    scene = Block("SCENE", collection=Collection())
    project.scenes = {"A": scene if case == "empty" else None}
    project.added = {scene: set(), Block("WORLD"): {scene}}
    assert project.op.execute(project.context) == {"CANCELLED"}
    assert project.op.report.call_args.args[0] == {level}
    assert set(project.users) == before
    assert project.context.scene.collection.all_objects == [project.room]
    assert project.context.selected_objects == [project.room]
    assert project.context.view_layer.objects.active is project.room


def test_save_keeps_world_driver_and_line_art_collection(project):
    source = project.scenes["Kit"]
    source.world = Block("WORLD", users=0)
    lines = Collection(users=0)
    project.added.update({source.world: {source, project.chair}, lines: {project.chair}})
    assert project.op.execute(project.context) == {"FINISHED"}
    assert source.world.use_fake_user and lines.use_fake_user


def test_cancel_preserves_handler_changes_and_adopted_dependencies(project):
    source = Block("SCENE", collection=Collection())
    world, image = Block("WORLD"), Block("IMAGE")
    project.scenes = {"Empty": source}
    project.added = {source: set(), world: {source}, image: {world}}
    copy, unrelated = Block("MESH"), Block("MESH", users=0)

    def handler(ctx):
        project.users[copy] = {project.room}
        project.users[unrelated] = set()
        project.users[world].add(project.room)

    project.handlers.blend_import_post.append(handler)
    assert project.op.execute(project.context) == {"CANCELLED"}
    assert {copy, unrelated, world, image} <= project.users.keys()
    assert source not in project.users and not unrelated.use_fake_user
    assert project.handlers.blend_import_post == [handler]


def test_missing_library_cancels_before_linking(project):
    missing = Block("LIBRARY", is_missing=True, filepath="//parts.blend")
    project.added[missing] = set()
    project.chair.source_library = missing
    project.chair.is_missing = True
    before = set(project.users)
    assert project.op.execute(project.context) == {"CANCELLED"}
    assert "parts.blend" in project.op.report.call_args.args[1]
    assert set(project.users) == before
    assert project.context.scene.collection.objects == [project.room]


def test_missing_object_in_available_library(project):
    project.chair.source_library = Block("LIBRARY", filepath="//parts.blend")
    project.chair.is_missing = True
    project.chair.name = "Chair"
    assert project.op.execute(project.context) == {"CANCELLED"}
    message = project.op.report.call_args.args[1]
    assert "Chair" in message and "parts.blend" in message and "not available" not in message


def test_cleanup_failure_reports_error_and_leaves_undo_step(project):
    project.data.batch_remove.side_effect = RuntimeError("Cannot remove scene")
    assert project.op.execute(project.context) == {"FINISHED"}
    project.op.report.assert_called_once_with({"ERROR"}, "Cannot remove scene")


@pytest.mark.parametrize("populated", [True, False])
def test_warn_about_linked_scenes_even_with_local_objects(project, populated):
    project.libraries = [SimpleNamespace(filepath="//external.blend", is_archive=False)]
    if not populated:
        project.scenes["Kit"].collection.objects.clear()
    assert project.op.execute(project.context) == ({"FINISHED"} if populated else {"CANCELLED"})
    assert any(level == {"WARNING"} and "linked scenes" in message.lower()
               for (level, message), _ in project.op.report.call_args_list)


@pytest.mark.parametrize("busy", ["edit", "bake"])
def test_picker_rechecks_before_import(project, busy):
    assert project.op.poll(project.context)
    if busy == "edit":
        project.append.poll.return_value = False
    else:
        modals = {"OBJECT_OT_lightprobe_cache_bake": object()}
        project.context.window_manager.windows.append(SimpleNamespace(modal_operators=modals))
    assert project.op.execute(project.context) == {"CANCELLED"}
    project.data.libraries.load.assert_not_called()


def test_enabled_child_of_excluded_parent_on_shared_path(project):
    child = Collection(project.chair)
    parent = Collection(children=[child])
    first, second = (Block("SCENE", collection=Collection(children=[parent])) for _ in range(2))
    branch = first.view_layers[0].layer_collection.children[0]
    branch.exclude = True
    branch.children[0].exclude = False
    first.view_layers[0].hidden.add(project.chair)
    project.scenes = {"First": first, "Second": second}
    project.added = {first: set(), second: set(), parent: {first, second}, child: {parent}, project.chair: {child}}
    assert project.op.execute(project.context) == {"FINISHED"}
    branch = project.context.view_layer.layer_collection.children[0]
    assert branch.exclude and not branch.children[0].exclude
    assert project.chair in project.context.view_layer.hidden


@pytest.mark.parametrize("holdout, indirect_only", [(True, False), (False, True)])
def test_import_copies_layer_render_flags(project, holdout, indirect_only):
    child = Collection(project.chair)
    source = Block("SCENE", collection=Collection(children=[child]))
    flags = source.view_layers[0].layer_collection.children[0]
    flags.holdout, flags.indirect_only = holdout, indirect_only
    project.scenes = {"Kit": source}
    project.added = {source: set(), child: {source}, project.chair: {child}}
    assert project.op.execute(project.context) == {"FINISHED"}
    imported = project.context.view_layer.layer_collection.children[0]
    assert (imported.holdout, imported.indirect_only) == (holdout, indirect_only)


def test_topbar_preserves_selection_when_viewport_filters_meshes(project):
    context = project.context
    project.chair.selected = True
    context.viewport.filtered.add(project.chair)
    assert project.op.execute(context) == {"FINISHED"}
    assert project.chair in context.scene.collection.objects
    context.viewport.filtered.clear()
    assert context.selected_objects == [project.room] and context.view_layer.objects.active is project.room


def test_import_arms_object_mode_reset_after_activation(project, monkeypatch):
    project.chair.mode = "TEXTURE_PAINT"
    active = []
    monkeypatch.setattr(workflow_module, "schedule_object_mode_reset",
                        lambda: active.append(project.context.view_layer.objects.active))
    assert project.op.execute(project.context) == {"FINISHED"}
    assert active == [project.chair]
