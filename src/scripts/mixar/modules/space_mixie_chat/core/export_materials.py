# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Export-time material swap shared by ``export_scene`` and ``export_asset``.

A Mixar paint slot is a node-group material that no exporter can read.
While an export runs, every slot whose active output reaches a Mixar group
is swapped to the Principled/image material that
``paint/core/asset_export/bake_and_assign.create_export_material`` builds from
the stack's BAKED channel images, which stay as they are. The swap is undone
and the temporary materials (with any image copy made for them) are freed on
exit. With ``keep_unbaked`` (an engine package, whose bake runs next) a stack
with NO baked channel is left alone: the swap would hand the exporter a flat
Principled with no image, and the package bake
(``export_bake.baked_procedural_materials``) only bakes what it can still see
as procedural. cs-go iter 4's map package wrote 0 images that way. Every
other export swaps every Mixar slot, as it always did.
"""

from contextlib import contextmanager

from .export_preflight import active_mixar_nodes


def has_baked_channel(tree) -> bool:
    """True when the stack has at least one baked channel image to export."""
    mp = getattr(tree, "mp", None)
    for channel in getattr(mp, "channels", ()) or ():
        node = tree.nodes.get(getattr(channel, "baked", "") or "")
        if node is not None and getattr(node, "image", None) is not None:
            return True
    return False


@contextmanager
def temporary_export_materials(meshes, keep_unbaked=False):
    """Swap every Mixar slot to a Principled/image material for export;
    ``keep_unbaked`` skips stacks with no baked channel (left for the bake)."""
    from mixar.modules.paint.core.asset_export.bake_and_assign import (
        create_export_material,
    )
    from mixar.modules.paint.core.asset_export.revert_material import (
        remove_export_material,
    )

    assignments, created, data_copies = [], [], {}
    try:
        for obj in meshes:
            original_index = obj.active_material_index
            try:
                for index, material in enumerate(list(obj.data.materials)):
                    nodes = active_mixar_nodes(material)
                    if not nodes or (keep_unbaked and not has_baked_channel(nodes[0].node_tree)):
                        continue
                    obj.active_material_index = index
                    export_material = create_export_material(
                        obj, nodes[0].node_tree.mp, nodes[0].node_tree, data_copies,
                    )
                    if export_material:
                        assignments.append((obj, index, material))
                        created.append(export_material)
            finally:
                obj.active_material_index = original_index
        yield
    finally:
        for obj, index, material in reversed(assignments):
            try:
                obj.data.materials[index] = material
            except Exception:
                pass
        for material in created:
            try:
                remove_export_material(material)
            except Exception:
                pass
