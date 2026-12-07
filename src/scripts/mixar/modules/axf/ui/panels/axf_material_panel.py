# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Material Properties > AxF: where an imported AxF material came from, how its model
compares with the device readings in its file, the EEVEE fit, and the baked standard
material other apps can read. A baked standard material shows its own short AxF panel."""

from bpy.types import Panel


def _axf_material(context):
    from mixar.modules.axf import constants as C

    mat = getattr(context, "material", None)
    if mat is None:
        return None
    from mixar.modules.axf.core.standard_bake import PROP_STANDARD_OF

    return mat if (mat.get(C.PROP_SOURCE_NAME) is not None or mat.get(PROP_STANDARD_OF)) else None


class MATERIAL_PT_mixar_axf(Panel):
    bl_label = "AxF"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "material"

    @classmethod
    def poll(cls, context):
        return _axf_material(context) is not None

    def draw(self, context):
        from mixar.modules.axf import constants as C
        from mixar.modules.axf.core import eevee_upgrade
        from mixar.modules.axf.core.device_text import device_check, reason_text
        from mixar.modules.common.i18n import iface_

        layout = self.layout
        mat = _axf_material(context)
        if self._draw_standard(layout, mat):
            return
        col = layout.column(align=True)
        col.label(text=iface_("Source: {name}").format(name=mat[C.PROP_SOURCE_NAME]),
                  translate=False, icon='FILE')
        kept = mat.get(C.PROP_ARCHIVE) is not None
        col.label(text=iface_("Original file kept in the .blend") if kept
                  else iface_("Original file not kept"), translate=False)
        from mixar.modules.axf.core.blender_import import PROP_TILEABLE

        tile = mat.get(PROP_TILEABLE)
        if tile and '"skipped"' not in tile:
            col.label(text="Made tileable at import (drift evened, seams covered)", icon='MESH_GRID')

        check = device_check(mat)
        if check is not None:
            box = layout.box()
            box.label(text="Model vs Device Readings", icon='DRIVER_DISTANCE')
            f = check["file"]
            box.label(text=iface_("File lobes: {mean:.2f} mean, {max:.2f} max dE00 (worst {geo})")
                      .format(mean=f["mean"], max=f["max"], geo=f["worst"]), translate=False)
            fit = check["fit"]
            if fit["requested"]:
                if fit["accepted"]:
                    box.label(text=iface_("Rendering device-fit lobes: {mean:.2f} mean, {max:.2f} max "
                                          "at unseen angles").format(mean=fit["held_out_mean"],
                                                                     max=fit["held_out_max"]),
                              translate=False, icon='CHECKMARK')
                    if fit["worse"]:
                        box.label(text=iface_("Trade-off: worse at {geos}").format(
                            geos=", ".join(fit["worse"])), translate=False)
                else:
                    box.label(text=iface_("Rendering the file's lobes: the refit was not used "
                                          "because {reason}").format(reason=reason_text(fit["reason"])),
                              translate=False)
            flop = check.get("flop", {})
            if flop.get("applied"):
                row = next((r for r in flop.get("readings", []) if r["geometry"] == flop.get("flop_geometry")), None)
                if row is not None:
                    box.label(text=iface_("Flop matched: {geo} darkened {pct:.0f}%").format(
                        geo=row["geometry"], pct=flop["flop_darkening"] * 100), translate=False, icon='CHECKMARK')
                    box.label(text=iface_("{before:.2f} -> {after:.2f} of the device; none below {deg:.0f} deg").format(
                        before=row["y_ratio_before"], after=row["y_ratio_after"], deg=flop["from_deg"]),
                        translate=False)
                    box.label(text="Fitted to one reading: approximate between angles")
            sub = box.column(align=True)
            sub.scale_y = 0.8
            sub.label(text=check["convention"], translate=False)

        from mixar.modules.axf.core import flake_mapping as fm

        if fm.has_mapping(mat):
            box = layout.box()
            box.label(text="Map Placement", icon='UV')
            if mat.get(fm.PROP_MAPPING) == fm.MAPPING_UV:
                if fm.PROP_UV_METRES in mat:       # placed before real-size UV maps
                    box.label(text="UV map with one measured scale: update for real size", icon='INFO')
                else:
                    # Always the "AxF Real Size" map: naming it truncated the line.
                    box.label(text="Real size along UV maps")
                # Stacked, not side by side: in a narrow Properties editor a row truncated
                # both labels ("Update fro…", "Use Box Project…").
                col = box.column(align=True)
                col.operator("mixie.axf_flake_mapping", text="Update from UV Maps",
                             icon='FILE_REFRESH').mapping = 'UV'
                col.operator("mixie.axf_flake_mapping", text="Use Box Projection").mapping = 'BOX'
            else:
                box.label(text="Box projection at real size")
                box.operator("mixie.axf_flake_mapping", text="Use UV Maps", icon='UV').mapping = 'UV'
            self._draw_map_scale(box, mat)

        nodes = [n for n in (mat.node_tree.nodes if mat.node_tree else [])
                 if n.bl_idname == C.NODE_IDNAME]
        if nodes and any(n.get(C.PROP_EEVEE_FIT) is None for n in nodes):
            row = layout.row()
            if eevee_upgrade.is_running():
                row.label(text="Fitting for EEVEE…", icon='SORTTIME')
            else:
                row.operator("mixie.axf_add_eevee_fit", icon='SHADING_RENDERED')

        bakeable = nodes or any(n.bl_idname == C.SVBRDF_NODE_IDNAME
                                for n in (mat.node_tree.nodes if mat.node_tree else []))
        if bakeable:
            from mixar.modules.axf.core.standard_bake import partner

            box = layout.box()
            box.label(text="Standard Material (for Export)", icon='EXPORT')
            # Stacked, not side by side: in a narrow Properties editor a row truncated
            # "Bake to Standard Material" once "Use Standard" joined it.
            col = box.column(align=True)
            col.operator("mixie.axf_bake_standard", icon='NODE_MATERIAL')
            if partner(mat) is not None:
                col.operator("mixie.axf_switch_material", text="Use Standard", icon='ARROW_LEFTRIGHT')

    @staticmethod
    def _draw_map_scale(box, mat) -> None:
        """Map Scale slider, the tile sizes it gives and the way back to the scan's size."""
        from mixar.modules.axf.core import map_scale
        from mixar.modules.common.i18n import iface_, n_

        if not hasattr(mat, "axf_map_scale"):
            return
        row = box.row(align=True)
        row.prop(mat, "axf_map_scale", text="Map Scale")
        row.operator("mixie.axf_map_scale_reset", text="", icon='LOOP_BACK')
        names = {map_scale.KIND_FLAKES: n_("Flakes"), map_scale.KIND_COAT: n_("Coat"),
                 map_scale.KIND_TEXTURE: n_("Texture")}
        col = box.column(align=True)
        col.scale_y = 0.8
        for kind, scan, now in map_scale.sizes(mat):
            size = (f"{now[0]:.1f} mm" if abs(now[0] - now[1]) < 0.05
                    else f"{now[0]:.1f} x {now[1]:.1f} mm")
            if abs(now[0] - scan[0]) < 1e-6:
                text = iface_("{kind}: {size} (scan size)").format(kind=iface_(names[kind]), size=size)
            else:
                text = iface_("{kind}: {size} (scan {scan:.1f} mm)").format(
                    kind=iface_(names[kind]), size=size, scan=scan[0])
            col.label(text=text, translate=False)

    @staticmethod
    def _draw_standard(layout, mat) -> bool:
        """A baked standard material: its fit and the way back. True when drawn."""
        import json

        from mixar.modules.axf.core.standard_bake import PROP_STANDARD_FIT, PROP_STANDARD_OF
        from mixar.modules.common.i18n import iface_

        if not mat.get(PROP_STANDARD_OF):
            return False
        col = layout.column(align=True)
        col.label(text=iface_("Baked from {name}").format(name=mat[PROP_STANDARD_OF]),
                  translate=False, icon='NODE_MATERIAL')
        from mixar.modules.axf.core.bake_checks import summary

        try:
            fit = json.loads(mat.get(PROP_STANDARD_FIT, "{}"))
        except (TypeError, ValueError):
            fit = {}
        if fit.get("kind") == "svbrdf":
            col.label(text="Texture maps: \"AxF_Maps\" UV map", icon='TEXTURE')
            col.label(text=iface_("Specular as IOR {ior:.2f} x Specular Tint").format(
                ior=fit.get("ior", 1.5)), translate=False)
        else:
            if "de_median" in fit:
                col.label(text=iface_("Differs by {median:.1f} dE00 typical").format(
                    median=fit["de_median"]), translate=False)
                col.label(text=iface_("{p90:.1f} at the 90th percentile").format(
                    p90=fit.get("de_p90", 0.0)), translate=False)
                col.label(text="(under one sharp light)")
            col.label(text="No colour shift with angle")
            if fit.get("flakes"):
                col.label(text="Flake maps: \"AxF_Flakes\" UV map", icon='TEXTURE')
            else:
                col.label(text="No flake maps (re-import the .axf to add them)")
            if fit.get("coat_normal"):
                col.label(text="Orange peel: \"AxF_Coat\" UV map", icon='TEXTURE')
        missing = summary(fit.get("not_carried"))
        if missing:
            col.label(text=missing, translate=False, icon='ERROR')
        col = layout.column(align=True)
        col.operator("mixie.axf_export_unreal_textures", icon='EXPORT')
        col.operator("mixie.axf_switch_material", text="Use AxF Material", icon='ARROW_LEFTRIGHT')
        return True


classes = (MATERIAL_PT_mixar_axf,)

