# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""File > Import / Export for X-Rite AxF materials (car paints and SVBRDFs).

Agent-drivable: ``bpy.ops.mixie.import_axf(filepath=...)`` imports without a
file browser. The material is only added to the file's materials (it shows in every
material dropdown and is kept on save); nothing is assigned unless a script passes
``assign=True``, which assigns it to the selected meshes and places its maps.
"""

import os
import shutil
import tempfile
import threading

import bpy
from bpy.props import BoolProperty, EnumProperty, StringProperty
from bpy.types import Operator
from bpy_extras.io_utils import ExportHelper, ImportHelper

from mixar.config.logging_config import get_logger

logger = get_logger(__name__)


def _import_message(mat, archive_source: bool) -> str:
    """One line: what was imported, whether the scan was kept, and the device check."""
    from mixar.modules.axf.core.device_text import device_check, reason_text
    from mixar.modules.common.i18n import rpt_

    kept = rpt_("original .axf kept in the .blend") if archive_source else rpt_("original .axf not kept")
    msg = rpt_("Imported {name} ({kept})").format(name=mat.name, kept=kept)
    check = device_check(mat)
    if check is None:
        return msg
    msg += rpt_("; file vs device {mean:.2f} / {max:.2f} dE00").format(
        mean=check["file"]["mean"], max=check["file"]["max"])
    fit = check["fit"]
    if fit["requested"]:
        if fit["accepted"]:
            msg += rpt_("; lobes fit to device (unseen angles {mean:.2f} / {max:.2f})").format(
                mean=fit["held_out_mean"], max=fit["held_out_max"])
        else:
            msg += rpt_("; file lobes kept: {reason}").format(reason=reason_text(fit["reason"]))
    flop = check.get("flop", {})
    if flop.get("requested"):
        row = next((r for r in flop.get("readings", []) if r["geometry"] == flop.get("flop_geometry")), None)
        if flop.get("applied") and row is not None:
            msg += rpt_("; flop darkened {pct:.0f}% ({geo} {before:.2f} -> {after:.2f} of the device)").format(
                pct=flop["flop_darkening"] * 100, geo=row["geometry"],
                before=row["y_ratio_before"], after=row["y_ratio_after"])
        else:
            msg += rpt_("; flop already matches the device")
    return msg


def _tileable_message(mat) -> str:
    """What Make Tileable did to an SVBRDF scan, if anything."""
    import json

    from mixar.modules.axf.core.blender_import import PROP_TILEABLE
    from mixar.modules.common.i18n import rpt_

    raw = mat.get(PROP_TILEABLE)
    if not raw:
        return ""
    info = json.loads(raw)
    if info.get("skipped"):
        return rpt_("; already tileable")
    return rpt_("; made tileable (worst line {before:.1f}x -> {after:.1f}x the texture's own)").format(
        before=max(info["worst_before"]), after=max(info["worst_after"]))


def _flake_mapping_message(mat, context, meshes) -> str:
    """Place the material's maps at real size on every assigned mesh ("AxF Real Size": each
    mesh's UV islands rescaled to metres, or a box projection where it has no usable UV
    map), and say what each mesh got."""
    from mixar.modules.axf.core import flake_mapping as fm
    from mixar.modules.axf.core import real_size_uv
    from mixar.modules.common.i18n import rpt_

    if not fm.has_mapping(mat):
        return ""
    results = real_size_uv.apply(mat, meshes)
    if not results:
        return ""
    along = [n for n, r in results if r["source"] == real_size_uv.SOURCE_UV]
    boxed = [(n, r["reason"]) for n, r in results if r["source"] != real_size_uv.SOURCE_UV]
    msg = rpt_("; maps at real size along the UV maps of {n} objects").format(n=len(along)) if along else ""
    if boxed:
        why = {fm.REASON_NO_UV: rpt_("no UV map"), fm.REASON_STRETCHED: rpt_("stretched UV map")}
        msg += rpt_("; box projection on {names}").format(
            names=", ".join(f"{n} ({why.get(r, r)})" for n, r in boxed[:4]) + (" …" if len(boxed) > 4 else ""))
    return msg


class MIXIE_OT_import_axf(Operator, ImportHelper):
    bl_idname = "mixie.import_axf"
    bl_label = "Import AxF Material"
    bl_description = (
        "Import an X-Rite AxF material (car paint or SVBRDF) that renders the measured "
        "data exactly in Cycles"
    )
    bl_options = {'REGISTER', 'UNDO'}

    filename_ext = ".axf"
    filter_glob: StringProperty(default="*.axf", options={'HIDDEN'})
    archive_source: BoolProperty(
        name="Keep Original File",
        description=(
            "Pack the original .axf into the .blend so it can be exported unchanged. The scan "
            "then travels with every copy of the .blend. Off: renders the same, cannot be "
            "exported back to .axf"
        ),
        default=True,
    )
    fit_to_device: BoolProperty(
        name="Fit Lobes to Device",
        description=(
            "Car paints with device readings in the file: refit the specular lobes to those "
            "readings and render the refit when it predicts unseen angles better than the "
            "file's own lobes. Off: render the file as stored. Export always writes the "
            "original file"
        ),
        default=False,
    )
    match_flop: BoolProperty(
        name="Match Flop Reading",
        description=(
            "Car paints with device readings in the file: darken the paint toward the flop "
            "(more than 24 degrees from the highlight) so it matches the instrument's flop "
            "reading, which the file's model shows too bright on metallics. Readings closer to "
            "the highlight are unchanged. Fitted to one reading, so approximate between angles. "
            "Export always writes the original file"
        ),
        default=False,
    )
    make_tileable: BoolProperty(
        name="Make Tileable",
        description=(
            "SVBRDF scans (interior leather, plastics, fabrics) that are plain crops: even out "
            "their slow brightness and relief drift and cover the break between repeats with "
            "matching texture from the same scan, so no line shows every tile. The tile keeps "
            "its size; about a fifth of the texels move. Off: the scan exactly as measured. "
            "Export always writes the original file"
        ),
        default=True,
    )
    # Import only adds the material; scripts may still assign it in the same call.
    assign: BoolProperty(
        name="Assign to Selected",
        description="Assign the material to the selected meshes (scripts only; the import "
                    "dialog never assigns)",
        default=False,
        options={'HIDDEN', 'SKIP_SAVE'},
    )
    flakes_along_uv: BoolProperty(
        name="Real Size Along UV Maps",
        description=(
            "Place the flakes, clear coat or texture along each selected mesh's UV map, every "
            "UV island rescaled to the scan's real size (works with CAD models in mm or cm and "
            "with islands at different densities). Meshes without a usable UV map get the box "
            "projection at real size instead. Off: box projection on every mesh. Only with "
            "Assign to Selected"
        ),
        default=True,
        options={'HIDDEN', 'SKIP_SAVE'},
    )

    def execute(self, context):
        options = dict(fit_to_device=self.fit_to_device, match_flop=self.match_flop,
                       make_tileable=self.make_tileable)
        # From the file browser the slow half runs on a worker so the app keeps drawing.
        # Blender reuses the registered operator on redo. It must finish inside execute.
        if (self.options.is_invoke and not bpy.app.background
                and not self.options.is_repeat and not self.options.is_repeat_last):
            return self._start_worker(context, options)

        from mixar.modules.axf.core.blender_import import import_axf

        try:
            mat = import_axf(self.filepath, archive_source=self.archive_source, **options)
        except Exception as e:  # noqa: BLE001 - surfaced to the user
            return self._fail(e)
        return self._finish(context, mat)

    def _start_worker(self, context, options):
        from mixar.modules.axf.core.blender_import import prepare_import
        from mixar.modules.common.i18n import rpt_

        tmp = tempfile.mkdtemp(prefix="mixar_axf_")
        job = {"tmp": tmp, "prepared": None, "error": None, "abandoned": False}
        path, lock = self.filepath, threading.Lock()

        def run():
            try:
                job["prepared"] = prepare_import(path, tmp, **options)
            except Exception as e:  # noqa: BLE001 - reported by the modal
                job["error"] = e
            with lock:
                if job["abandoned"]:          # nobody left to remove the folder
                    shutil.rmtree(tmp, ignore_errors=True)

        self._job, self._lock = job, lock
        self._thread = threading.Thread(target=run, name="axf_import", daemon=True)
        self._thread.start()
        self._timer = context.window_manager.event_timer_add(0.1, window=context.window)
        context.window_manager.modal_handler_add(self)
        self.report({'INFO'}, rpt_("Importing {name}…").format(name=os.path.basename(path)))
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if event.type != 'TIMER' or self._thread.is_alive():
            return {'PASS_THROUGH'}
        from mixar.modules.axf.core.blender_import import build_import

        context.window_manager.event_timer_remove(self._timer)
        try:
            if self._job["error"] is not None:
                return self._fail(self._job["error"])
            try:
                mat = build_import(self._job["prepared"], archive_source=self.archive_source)
            except Exception as e:  # noqa: BLE001 - surfaced to the user
                return self._fail(e)
            return self._finish(context, mat)
        finally:
            shutil.rmtree(self._job["tmp"], ignore_errors=True)

    def cancel(self, context):
        """A file load or quit ends the import: whoever finishes last removes tmp."""
        context.window_manager.event_timer_remove(self._timer)
        with self._lock:
            self._job["abandoned"] = True
            if not self._thread.is_alive():
                shutil.rmtree(self._job["tmp"], ignore_errors=True)

    def _fail(self, error):
        from mixar.modules.axf.core.cpa2_reader import AxfFormatError
        from mixar.modules.common.i18n import rpt_

        if isinstance(error, AxfFormatError):
            self.report({'ERROR'}, str(error))
        else:
            logger.error("[AxF] import of %s failed", os.path.basename(self.filepath), exc_info=error)
            self.report({'ERROR'}, rpt_("AxF import failed: {error}").format(error=error))
        return {'CANCELLED'}

    def _finish(self, context, mat):
        meshes = [o for o in context.selected_objects if o.type == 'MESH'] if self.assign else []
        if not meshes:
            mat.use_fake_user = True      # unassigned: keep it in the file on save
        for obj in meshes:
            if obj.data.materials:
                obj.data.materials[0] = mat
            else:
                obj.data.materials.append(mat)
        msg = _import_message(mat, self.archive_source) + _tileable_message(mat)
        if not meshes:
            from mixar.modules.common.i18n import rpt_

            msg += rpt_("; added to the material list, not assigned")
        elif self.flakes_along_uv:
            msg += _flake_mapping_message(mat, context, meshes)
        self.report({'INFO'}, msg)
        return {'FINISHED'}


class MIXIE_OT_export_axf(Operator, ExportHelper):
    bl_idname = "mixie.export_axf"
    bl_label = "Export AxF Material"
    bl_description = ("Write the active material's AxF file: the original byte for byte, or with "
                      "the changes made on its AxF Car Paint node written into it")

    filename_ext = ".axf"
    filter_glob: StringProperty(default="*.axf", options={'HIDDEN'})
    mode: EnumProperty(
        name="Export",
        items=(
            ('ORIGINAL', "Original (As Measured)",
             "The imported file byte for byte; changes made on the node are not included"),
            ('EDITED', "With My Edits",
             "A new AxF with Tint, Flake Strength and Orange Peel written into its data; "
             "instrument readings and the vendor preview are removed"),
        ),
        default='ORIGINAL',
    )

    @classmethod
    def poll(cls, context):
        from mixar.modules.axf import constants as C

        obj = context.active_object
        mat = obj.active_material if obj else None
        if mat is None or mat.get(C.PROP_SOURCE_NAME) is None:
            cls.poll_message_set("The active material is not an imported AxF material")
            return False
        if mat.get(C.PROP_ARCHIVE) is None:
            cls.poll_message_set(
                "This material's original .axf is not in the file; re-import the .axf to export it")
            return False
        return True

    @staticmethod
    def _edits(context):
        from mixar.modules.axf import constants as C
        from mixar.modules.axf.core.edit_export import material_edits

        return material_edits(context.active_object.active_material, C.NODE_IDNAME)

    def invoke(self, context, event):
        edits, problems = self._edits(context)
        self.mode = 'EDITED' if edits and not problems else 'ORIGINAL'
        return super().invoke(context, event)

    def draw(self, context):
        import textwrap

        from mixar.modules.axf.core.edit_export import scan_edits
        from mixar.modules.common.i18n import iface_

        layout = self.layout
        edits, problems = self._edits(context)
        if not edits:
            layout.label(text="Exporting original file", icon='FILE')
            if scan_edits(context.active_object.active_material):
                layout.label(text="Scan edits omitted", icon='ERROR')
            return
        layout.prop(self, "mode", expand=True)
        box = layout.box()
        box.label(text="Changed on the node:")
        for name, value in edits.items():
            text = iface_("linked") if isinstance(value, str) else (
                ", ".join(f"{v:.3f}" for v in value) if isinstance(value, tuple) else f"{value:.3f}")
            box.label(text=iface_("{name}: {value}").format(name=iface_(name), value=text))
        for problem in problems:
            for i, line in enumerate(textwrap.wrap(problem, width=19)):
                box.label(text=line, translate=False, icon='ERROR' if i == 0 else 'BLANK1')
        if self.mode == 'ORIGINAL':
            box.label(text="Edits omitted", icon='INFO')

    def execute(self, context):
        from mixar.modules.axf import constants as C
        from mixar.modules.axf.core.blender_import import export_axf
        from mixar.modules.axf.core.edit_export import export_with_edits, scan_edits
        from mixar.modules.common.i18n import iface_, rpt_

        mat = context.active_object.active_material
        edits, problems = self._edits(context)
        name = os.path.basename(self.filepath)
        if self.mode == 'EDITED' and edits:
            if problems:
                self.report({'ERROR'}, rpt_("Cannot write these changes to AxF: {problems}").format(
                    problems="; ".join(problems)))
                return {'CANCELLED'}
            try:
                report = export_with_edits(mat, self.filepath, C.NODE_IDNAME)
            except Exception as e:  # noqa: BLE001 - surfaced to the user below
                logger.exception("[AxF] edited export of %s failed", mat.name)
                self.report({'ERROR'}, rpt_("AxF export failed: {error}").format(error=e))
                return {'CANCELLED'}
            logger.info("[AxF] edited export %s: %s", name, report)
            msg = rpt_("Exported {name} with {edits}").format(name=name, edits=", ".join(report["written"]))
            if "tint_table" in report:
                msg += rpt_("; tint: {how}").format(how=report["tint_table"])
            self.report({'INFO'}, msg)
            return {'FINISHED'}
        try:
            digest = export_axf(mat, self.filepath)
        except Exception as e:  # noqa: BLE001 - surfaced to the user below
            logger.exception("[AxF] export of %s failed", mat.name)
            self.report({'ERROR'}, rpt_("AxF export failed: {error}").format(error=e))
            return {'CANCELLED'}
        omitted = list(edits) + scan_edits(mat)
        if omitted:
            self.report({'WARNING'}, rpt_(
                "Exported the original {name}. Your changes ({edits}) are not in it").format(
                name=name, edits=", ".join(iface_(key) for key in omitted)))
        else:
            self.report({'INFO'}, rpt_("Exported {name} (sha256 {digest})").format(name=name, digest=digest[:12]))
        return {'FINISHED'}


class MIXIE_OT_remove_axf_sources(Operator):
    bl_idname = "mixie.remove_axf_sources"
    bl_label = "Remove Embedded AxF Originals"
    bl_description = (
        "Delete the original .axf scans packed into this .blend (for example before sharing "
        "it). AxF materials keep rendering exactly; they can no longer be exported to .axf"
    )
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        from mixar.modules.axf.core.blender_import import archived_sources

        if not archived_sources():
            cls.poll_message_set("This file holds no original .axf scans")
            return False
        return True

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(
            self, event, title="Remove embedded AxF originals?",
            message="AxF materials keep rendering; exporting them to .axf will need a re-import.",
            confirm_text="Remove")

    def execute(self, context):
        from mixar.modules.axf.core.blender_import import remove_archived_sources

        from mixar.modules.common.i18n import rpt_

        n = remove_archived_sources()
        self.report({'INFO'}, rpt_("Removed {count} embedded .axf file(s); save to make it permanent").format(
            count=n))
        return {'FINISHED'}


def _menu_import(self, context):
    self.layout.operator(MIXIE_OT_import_axf.bl_idname, text="X-Rite AxF Material (.axf)")


def _menu_export(self, context):
    self.layout.operator(MIXIE_OT_export_axf.bl_idname, text="X-Rite AxF Material (.axf)")


def _menu_cleanup(self, context):
    self.layout.separator()
    self.layout.operator(MIXIE_OT_remove_axf_sources.bl_idname)


classes = (MIXIE_OT_import_axf, MIXIE_OT_export_axf, MIXIE_OT_remove_axf_sources)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_file_import.append(_menu_import)
    bpy.types.TOPBAR_MT_file_export.append(_menu_export)
    bpy.types.TOPBAR_MT_file_cleanup.append(_menu_cleanup)


def unregister():
    bpy.types.TOPBAR_MT_file_cleanup.remove(_menu_cleanup)
    bpy.types.TOPBAR_MT_file_export.remove(_menu_export)
    bpy.types.TOPBAR_MT_file_import.remove(_menu_import)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
