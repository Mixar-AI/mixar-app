# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Scene Gen Experimental — Step 3 & 4 drawer helpers.

Extracted from ``moodboard_sidebar_panel._draw_scene_gen_exp`` to keep
file sizes under 500 lines.
"""

from collections import Counter

import bpy

from mixar.modules.common.utils.ui_lists import cached_rows

from mixar.modules.common.i18n import iface_, n_
from mixar.modules.moodboard.constants import SEP_INTRA
from .sidebar_ui_helpers import (
    draw_section_box, draw_section_separator, draw_dropdown,
    draw_toggle, draw_status_badge,
)


def _get_label_chain_ids(tab):
    """Return the set of chain_ids from the current labels."""
    return {obj.chain_id for obj in tab.objects if obj.chain_id}


# ---------------------------------------------------------------------------
# Pipeline status icons per label (shown in the Step 1 list)
# ---------------------------------------------------------------------------

def _chain_counts():
    def collect():
        high, low = Counter(), Counter()
        for obj in bpy.data.objects:
            if obj.type != 'MESH' or "mixar_chain_id" not in obj:
                continue
            chain = obj.get("mixar_chain_id")
            if not isinstance(chain, str):
                continue
            if obj.name.endswith("_high"):
                high[chain] += 1
            elif obj.name.endswith("_low"):
                low[chain] += 1
        return high, low

    return cached_rows("mesh_chains", None, collect)


def _image_counts(scene):
    items = scene.mixie_moodboard_images
    return cached_rows("media_chains", (scene.session_uid, len(items)),
                       lambda: Counter(item.chain_id for item in items if item.image))


def draw_label_pipeline_icons(row, chain_id, scene):
    """Append the generation stages available for this label."""
    if not chain_id:
        return
    if _image_counts(scene)[chain_id]:
        row.label(text="", icon='IMAGE_DATA')
    high, low = _chain_counts()
    if high[chain_id]:
        row.label(text="", icon='MESH_DATA')
    if low[chain_id]:
        row.label(text="", icon='MOD_REMESH')


# ---------------------------------------------------------------------------
# Step 3: HP generation
# ---------------------------------------------------------------------------

def draw_step3_hp(layout, context, tab):
    """Draw Step 3: Generate HP Meshes section."""
    scene = context.scene

    step3 = draw_section_box(layout, n_("Step 3: Generate HP Meshes"), icon='MESH_DATA')
    step3_enabled = tab.has_result and len(tab.objects) > 0
    step3.enabled = step3_enabled

    # Settings
    settings = step3.column(align=True)
    settings.use_property_split = True
    settings.use_property_decorate = False
    draw_dropdown(settings, tab, "hp_model_version", text="Model")
    draw_dropdown(settings, tab, "hp_generate_type", text="Type")
    draw_toggle(settings, tab, "hp_enable_pbr", text="Enable PBR")
    settings.prop(tab, "hp_face_count", text="Face Count", slider=True)
    if tab.hp_generate_type == 'LowPoly':
        draw_dropdown(settings, tab, "hp_polygon_type", text="Polygon Type")

    # Count eligible images (auto-resolved from checked labels)
    checked_chain_ids = {
        obj.chain_id for obj in tab.objects
        if obj.selected and obj.chain_id
    }
    images = _image_counts(scene) if checked_chain_ids else {}
    eligible_count = sum(images[key] for key in checked_chain_ids)

    step3.separator(factor=SEP_INTRA)
    btn_row = step3.row(align=True)
    btn_row.scale_y = 1.2
    btn_row.enabled = step3_enabled and eligible_count > 0
    btn_row.operator(
        "mixie.scene_gen_exp_generate_hp",
        text=(iface_("Generate HP ({count})").format(count=eligible_count)
              if eligible_count else iface_("Generate HP")),
        translate=False,
        icon='MESH_DATA',
    )

    # Queue lives in the unified sidebar Queue panel — cancel-all shortcut only.
    hp_generating = getattr(scene, 'mixie_scene_gen_hp_is_generating', False)
    if hp_generating:
        from mixar.modules.common.job_queue.constants import FEATURE_SCENE_GEN_HP
        cancel_row = step3.row(align=True)
        cancel_row.scale_x = 0.6
        c_op = cancel_row.operator(
            "mixie.queue_cancel_all", text="Cancel All", icon='CANCEL',
        )
        c_op.feature_key = FEATURE_SCENE_GEN_HP


# ---------------------------------------------------------------------------
# Step 4: LP retopology
# ---------------------------------------------------------------------------

def draw_step4_lp(layout, context, tab):
    """Draw Step 4: Generate LP Meshes section."""
    scene = context.scene

    step4 = draw_section_box(layout, n_("Step 4: Generate LP Meshes"), icon='MOD_REMESH')
    step4_enabled = tab.has_result and len(tab.objects) > 0
    step4.enabled = step4_enabled

    # Settings
    settings = step4.column(align=True)
    settings.use_property_split = True
    settings.use_property_decorate = False
    draw_dropdown(settings, tab, "lp_polygon_type", text="Polygon Type")
    draw_dropdown(settings, tab, "lp_face_level", text="Face Level")
    settings.prop(tab, "lp_post_process", text="Post-Processing")

    # Count eligible HP meshes (auto-resolved from checked labels)
    checked_chain_ids = {
        obj.chain_id for obj in tab.objects
        if obj.selected and obj.chain_id
    }
    high = _chain_counts()[0] if checked_chain_ids else {}
    eligible_count = sum(high[key] for key in checked_chain_ids)

    step4.separator(factor=SEP_INTRA)
    btn_row = step4.row(align=True)
    btn_row.scale_y = 1.2
    btn_row.enabled = step4_enabled and eligible_count > 0
    btn_row.operator(
        "mixie.scene_gen_exp_generate_lp",
        text=(iface_("Generate LP ({count})").format(count=eligible_count)
              if eligible_count else iface_("Generate LP")),
        translate=False,
        icon='MOD_REMESH',
    )

    # Queue lives in the unified sidebar Queue panel — cancel-all shortcut only.
    lp_generating = getattr(scene, 'mixie_scene_gen_lp_is_generating', False)
    if lp_generating:
        from mixar.modules.common.job_queue.constants import FEATURE_SCENE_GEN_LP
        cancel_row = step4.row(align=True)
        cancel_row.scale_x = 0.6
        c_op = cancel_row.operator(
            "mixie.queue_cancel_all", text="Cancel All", icon='CANCEL',
        )
        c_op.feature_key = FEATURE_SCENE_GEN_LP


# ---------------------------------------------------------------------------
# Step 5: Place in Scene
# ---------------------------------------------------------------------------

def draw_step5_place(layout, context, tab):
    """Draw Step 5: Place in Scene section."""
    from .operators.scene_gen_exp_place_ops import count_placeable

    step5 = draw_section_box(layout, n_("Step 5: Place in Scene"), icon='PIVOT_MEDIAN')
    step5_enabled = tab.has_result and len(tab.objects) > 0
    step5.enabled = step5_enabled

    draw_dropdown(step5, tab, "place_mesh_type", text="Mesh Type")

    eligible = count_placeable(context) if step5_enabled else 0

    step5.separator(factor=SEP_INTRA)
    btn_row = step5.row(align=True)
    btn_row.scale_y = 1.2
    btn_row.enabled = step5_enabled and eligible > 0
    btn_row.operator(
        "mixie.scene_gen_exp_place_in_scene",
        text=(iface_("Place in Scene ({count})").format(count=eligible)
              if eligible else iface_("Place in Scene")),
        translate=False,
        icon='PIVOT_MEDIAN',
    )
