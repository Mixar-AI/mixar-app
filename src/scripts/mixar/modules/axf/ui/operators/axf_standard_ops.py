# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Material Properties > AxF > Bake to Standard Material, and the switch between the two.

The fit runs on a worker thread while this modal operator waits on a timer, so the
interface stays responsive; Esc stops waiting and leaves the scene unchanged."""

import threading

import bpy
from bpy.props import BoolProperty
from bpy.types import Operator


def _active_material(context):
    obj = context.active_object
    return getattr(context, "material", None) or (obj.active_material if obj else None)


class MIXIE_OT_axf_bake_standard(Operator):
    bl_idname = "mixie.axf_bake_standard"
    bl_label = "Bake to Standard Material"
    bl_description = (
        "Fit a standard Principled material with a clear coat to this measured car paint and "
        "put it on the selected meshes, so glTF, FBX and USD export carry the paint. The AxF "
        "material is kept and can be switched back"
    )
    bl_options = {'REGISTER', 'UNDO'}

    flakes: BoolProperty(
        name="Flake Maps",
        description=("Add tiling flake maps (colour, metallic, roughness, normal) read through an "
                     "\"AxF Flakes\" UV map at the paint's real scale; off: a plain material"),
        default=True,
    )
    selected_only: BoolProperty(
        name="Selected Objects",
        description="Change the selected meshes that use this material; off: every mesh in the file",
        default=True,
    )

    _timer = None
    _thread = None

    @classmethod
    def poll(cls, context):
        from mixar.modules.axf.core.standard_bake import car_paint_node

        if car_paint_node(_active_material(context)) is None:
            cls.poll_message_set("The active material is not an AxF car paint")
            return False
        return True

    def invoke(self, context, event):
        from mixar.modules.axf.core import standard_bake
        from mixar.modules.common.i18n import rpt_

        self._mat_name = _active_material(context).name
        try:
            job = standard_bake.gather(bpy.data.materials[self._mat_name])
        except (ValueError, AttributeError) as e:
            self.report({'ERROR'}, rpt_("Cannot bake: {error}").format(error=e))
            return {'CANCELLED'}
        self._lock = threading.Lock()
        self._result = None

        def done(result):
            with self._lock:
                self._result = result

        self._thread = standard_bake.start(job, done, flakes=self.flakes)
        wm = context.window_manager
        self._timer = wm.event_timer_add(0.2, window=context.window)
        wm.modal_handler_add(self)
        self.report({'INFO'}, "Fitting a standard material to the measured paint…")
        return {'RUNNING_MODAL'}

    def execute(self, context):
        # Scripts and the agent: the same work, waiting for the fit (a few seconds).
        from mixar.modules.axf.core import standard_bake

        mat = _active_material(context)
        job = standard_bake.gather(mat)
        box = {}
        standard_bake.start(job, lambda r: box.setdefault("r", r), flakes=self.flakes).join()
        return self._finish(context, mat, box["r"])

    def modal(self, context, event):
        if event.type == 'ESC':
            self._stop(context)
            self.report({'INFO'}, "Bake to Standard Material stopped")
            return {'CANCELLED'}
        if event.type != 'TIMER':
            return {'PASS_THROUGH'}
        with self._lock:
            result = self._result
        if result is None:
            return {'PASS_THROUGH'}
        self._stop(context)
        mat = bpy.data.materials.get(self._mat_name)
        if mat is None:
            self.report({'ERROR'}, "The AxF material was removed while fitting")
            return {'CANCELLED'}
        return self._finish(context, mat, result)

    def _stop(self, context):
        if self._timer is not None:
            context.window_manager.event_timer_remove(self._timer)
            self._timer = None

    def _finish(self, context, mat, result):
        from mixar.modules.axf import constants as C
        from mixar.modules.axf.core import standard_bake
        from mixar.modules.common.i18n import rpt_

        if isinstance(result, Exception):
            self.report({'ERROR'}, rpt_("Bake to Standard Material failed: {error}").format(error=result))
            return {'CANCELLED'}
        std = standard_bake.build_material(mat, result)
        objects = context.selected_objects if self.selected_only else list(bpy.data.objects)
        if context.active_object is not None and context.active_object not in objects:
            objects = list(objects) + [context.active_object]
        objects = [o for o in objects if o.type == 'MESH'
                   and any(s.material is mat for s in o.material_slots)]
        standard_bake.add_flake_uvs(objects, result)
        changed = standard_bake.swap_material(objects, mat, std)
        if result.get("flake_maps"):
            msg = rpt_("{name} with flake maps on {slots} slot(s): {median:.1f} dE00 typical under a sharp light")
        elif self.flakes and standard_bake.car_paint_node(mat).get(C.PROP_FLAKE_GRAIN) is None:
            msg = rpt_("{name} on {slots} slot(s), without flakes: re-import the .axf to bake flake maps")
        else:
            msg = rpt_("{name} on {slots} slot(s): {median:.1f} dE00 typical under a sharp light")
        self.report({'INFO'}, msg.format(name=std.name, slots=changed, median=result["de_median"]))
        return {'FINISHED'}


class MIXIE_OT_axf_switch_material(Operator):
    bl_idname = "mixie.axf_switch_material"
    bl_label = "Switch AxF / Standard"
    bl_description = "Swap the measured AxF material and its baked standard material on the selected meshes"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        from mixar.modules.axf.core.standard_bake import partner

        if partner(_active_material(context)) is None:
            cls.poll_message_set("This material has no baked standard material")
            return False
        return True

    def execute(self, context):
        from mixar.modules.axf.core.standard_bake import partner, swap_material
        from mixar.modules.common.i18n import rpt_

        mat = _active_material(context)
        other = partner(mat)
        objects = list(context.selected_objects)
        if context.active_object is not None and context.active_object not in objects:
            objects.append(context.active_object)
        changed = swap_material(objects, mat, other)
        self.report({'INFO'}, rpt_("{name} on {slots} slot(s)").format(name=other.name, slots=changed))
        return {'FINISHED'}


classes = (MIXIE_OT_axf_bake_standard, MIXIE_OT_axf_switch_material)
