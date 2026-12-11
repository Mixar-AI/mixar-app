# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Canvas template strip order; the native host scrolls the full row."""

from ..constants import NODE_TEMPLATES


def canvas_template_strip_items(items=NODE_TEMPLATES):
    """Lead with 3D, video and mesh; preserve registry order for the rest."""
    priority = ('MODEL_3D', 'VIDEO_GEN', 'MESH_REFERENCE')
    items = tuple(items)
    return (tuple(item for key in priority for item in items if item[0] == key)
            + tuple(item for item in items if item[0] not in priority))
