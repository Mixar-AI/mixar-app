# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Material Properties > AxF (baked standard material) > Export Texture Set for Unreal.

Picks a folder, copies the material's inputs on the main thread (core/unreal_textures.py
gather: constants and packed PNG bytes) and decodes, converts and writes on a worker
thread while this modal operator waits on a timer. Writes files only; the scene is not
changed."""

import threading

import bpy
from bpy.props import StringProperty
from bpy.types import Operator


def _standard_material(context):
    from mixar.modules.axf.core.standard_bake import PROP_STANDARD_OF

    obj = context.active_object
    mat = getattr(context, "material", None) or (obj.active_material if obj else None)
    return mat if mat is not None and mat.get(PROP_STANDARD_OF) else None


class MIXIE_OT_axf_export_unreal_textures(Operator):
    bl_idname = "mixie.axf_export_unreal_textures"
    bl_label = "Export Texture Set for Unreal"
    bl_description = (
        "Write this baked material's values as texture maps in Unreal's conventions (base "
        "colour, ORM, specular, DirectX normals, clear coat) with a guide saying which pin, "
        "UV channel and texture setting each map takes, so nothing depends on Unreal's importers"
    )
    bl_options = {'REGISTER'}

    directory: StringProperty(subtype='DIR_PATH', options={'SKIP_SAVE'})
    filter_folder: bpy.props.BoolProperty(default=True, options={'HIDDEN', 'SKIP_SAVE'})

    _timer = None

    @classmethod
    def poll(cls, context):
        if _standard_material(context) is None:
            cls.poll_message_set("The active material is not a baked standard material")
            return False
        return True

    def invoke(self, context, event):
        self._from_ui = True                         # the folder browser then calls execute
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def _start(self, context):
        from mixar.modules.axf.core import unreal_textures as ut

        job = ut.gather(_standard_material(context))
        folder = bpy.path.abspath(self.directory)
        self._lock = threading.Lock()
        self._result = None

        def run():
            try:
                res = ut.export(job, folder)
            except Exception as e:  # noqa: BLE001 - surfaced by the operator
                res = e
            with self._lock:
                self._result = res

        thread = threading.Thread(target=run, name="axf_unreal_textures", daemon=True)
        thread.start()
        return thread

    def execute(self, context):
        from mixar.modules.common.i18n import rpt_

        if not self.directory:
            self.report({'ERROR'}, "Choose a folder for the texture set")
            return {'CANCELLED'}
        try:
            thread = self._start(context)
        except (ValueError, OSError) as e:
            self.report({'ERROR'}, rpt_("Cannot export the texture set: {error}").format(error=e))
            return {'CANCELLED'}
        # Redo retains _from_ui, but Blender already owns the registered operator.
        if (self.options.is_repeat or self.options.is_repeat_last
                or not getattr(self, "_from_ui", False) or context.window is None):
            thread.join()
            return self._finish(self._result)
        wm = context.window_manager
        self._timer = wm.event_timer_add(0.2, window=context.window)
        wm.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if event.type != 'TIMER':
            return {'PASS_THROUGH'}
        with self._lock:
            result = self._result
        if result is None:
            return {'PASS_THROUGH'}
        context.window_manager.event_timer_remove(self._timer)
        self._timer = None
        return self._finish(result)

    def _finish(self, result):
        from mixar.modules.common.i18n import rpt_

        if isinstance(result, Exception):
            self.report({'ERROR'}, rpt_("Export Texture Set for Unreal failed: {error}").format(error=result))
            return {'CANCELLED'}
        self.report({'INFO'}, rpt_("{count} maps and README.txt written to {folder}").format(
            count=len(result["maps"]), folder=result["folder"]))
        return {'FINISHED'}


classes = (MIXIE_OT_axf_export_unreal_textures,)
