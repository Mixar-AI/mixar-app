# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

from collections import defaultdict

import bpy
from bpy.props import StringProperty
from bpy.types import Operator
from bpy_extras.io_utils import ImportHelper

from mixar.modules.common.i18n import rpt_


def _copy_collection_visibility(sources, destination):
    # Excluding a parent also sets every child. Restore each path parent first.
    paths = defaultdict(list)
    for source in sources:
        for child in source.children:
            paths[child.collection].append(child)
    for target in destination.children:
        if children := paths.get(target.collection):
            target.hide_viewport = any(child.hide_viewport for child in children)
            target.holdout = any(child.holdout for child in children)
            target.indirect_only = any(child.indirect_only for child in children)
            exclude = any(child.exclude for child in children)
            if target.exclude != exclude:
                target.exclude = exclude
            _copy_collection_visibility(children, target)


def _append_scenes(filepath, added):
    # Other handlers may create IDs or run their own append, even on cancellation.
    before = {block.session_uid for block in bpy.data.user_map()}
    token = None
    missing = None

    def begin(ctx):
        nonlocal token
        if token is None:
            token = ctx.as_pointer()

    def capture(ctx):
        nonlocal missing
        if ctx.as_pointer() != token:
            return
        for item in ctx.import_items:
            block, library = item.id, item.source_library
            for data in (block, library):
                if data and data.session_uid not in before:
                    added.add(data.session_uid)
            if library and (library.is_missing or (block and block.is_missing)):
                missing = library.filepath, None if library.is_missing else block.name

    handlers = bpy.app.handlers
    handlers.blend_import_pre.insert(0, begin)
    handlers.blend_import_post.insert(0, capture)
    try:
        with bpy.data.libraries.load(filepath, recursive=True) as (source, target):
            target.scenes = source.scenes
            has_libraries = bool(source.libraries)
    finally:
        handlers.blend_import_pre.remove(begin)
        handlers.blend_import_post.remove(capture)
    if missing:
        path, name = missing
        if name:
            raise ValueError(f"{rpt_('Resource not found')} — {name} ({path})")
        raise ValueError(rpt_("Library '{library}' is not available").format(library=path))
    return target.scenes, has_libraries


def _remove_scene_data(added, open_scene):
    users = bpy.data.user_map()
    imported = {block for block in users if block.session_uid in added}
    # Deleting a library also deletes all its linked IDs.
    for block in users:
        if block.library in imported:
            users[block.library].add(block)

    # The destination scene and other handlers can both take ownership.
    keep = {block for block in imported if users[block] - imported}
    dependencies = defaultdict(list)
    for block in imported:
        for owner in users[block]:
            dependencies[owner].append(block)

    pending = list(keep)
    remap = set()
    while pending:
        for block in dependencies[pending.pop()]:
            if block in keep:
                continue
            if block.id_type == 'SCENE' and not block.library:
                remap.add(block)
            else:
                keep.add(block)
                pending.append(block)

    for scene in remap:
        # Keep driver targets without transferring the temporary scene's fake user.
        scene.use_fake_user = False
        scene.user_remap(open_scene)
    discard = imported - keep
    if discard:
        bpy.data.batch_remove(discard)
    # A discarded scene or collection may have been a target's last counted user.
    for block in keep:
        if not block.users and not block.library:
            block.use_fake_user = True


def _link_objects(scenes, destination):
    imported = set()
    hidden = set()
    for scene in scenes:
        layer = scene.view_layers[0]
        # hide_get syncs the unshown layer and returns False for excluded objects.
        for obj in scene.collection.all_objects:
            imported.add(obj)
            if obj.hide_get(view_layer=layer):
                hidden.add(obj)
    if not imported:
        return imported

    # Scenes can share both collections and direct members.
    roots = [scene.collection for scene in scenes]
    for child in dict.fromkeys(child for root in roots for child in root.children):
        destination.collection.children.link(child)
    for obj in dict.fromkeys(obj for root in roots for obj in root.objects):
        destination.collection.objects.link(obj)
    sources = [scene.view_layers[0].layer_collection for scene in scenes]
    for layer in destination.view_layers:
        _copy_collection_visibility(sources, layer.layer_collection)
        # Excluding a parent can recreate its children's bases.
        for obj in layer.objects:
            if obj in imported:
                obj.select_set(False, view_layer=layer)
                if obj in hidden:
                    obj.hide_set(True, view_layer=layer)
    return imported


class MIXAR_OT_import_blend(Operator, ImportHelper):
    bl_idname = "mixar.import_blend"
    bl_label = "Import from Blender"
    bl_options = {'UNDO'}

    filter_glob: StringProperty(default="*.blend", options={'HIDDEN'})

    @classmethod
    def poll(cls, context):
        return (context.scene is not None and context.scene.is_editable and bpy.ops.wm.append.poll()
                and not any(win.modal_operators.get("OBJECT_OT_lightprobe_cache_bake")
                            for win in context.window_manager.windows))

    def execute(self, context):
        if not self.poll(context):
            return {'CANCELLED'}

        added = set()
        try:
            scenes, has_libraries = _append_scenes(self.filepath, added)
            if any(scene is None or scene.is_missing for scene in scenes):
                raise ValueError(rpt_("That file cannot be read"))
            imported = _link_objects(scenes, context.scene)
            if has_libraries:
                self.report({'WARNING'}, "Only local scenes are imported. Linked scenes are skipped")
            elif not imported:
                self.report({'WARNING'}, "No objects detected")
        except (OSError, ValueError, RuntimeError, ReferenceError) as exc:
            self.report({'ERROR'}, str(exc))
            imported = None

        if added:
            try:
                _remove_scene_data(added, context.scene)
            except RuntimeError as exc:
                self.report({'ERROR'}, str(exc))
                return {'FINISHED'}  # Keep an undo step for incomplete cleanup.
        if not imported:
            return {'CANCELLED'}

        # A topbar invocation has no viewport filters of its own.
        area = context.area
        if not area or area.type != 'VIEW_3D':
            area = next((a for a in context.screen.areas if a.type == 'VIEW_3D'), area)
        with context.temp_override(area=area):
            selectable = [obj for obj in context.selectable_objects if obj in imported]
            if selectable:
                for obj in context.selected_objects:
                    obj.select_set(False)
                for obj in selectable:
                    obj.select_set(True)
                context.view_layer.objects.active = selectable[0]
                if selectable[0].mode != 'OBJECT':
                    from mixar.bootstrap.workflow_module import schedule_object_mode_reset
                    schedule_object_mode_reset()
        return {'FINISHED'}


classes = (MIXAR_OT_import_blend,)
