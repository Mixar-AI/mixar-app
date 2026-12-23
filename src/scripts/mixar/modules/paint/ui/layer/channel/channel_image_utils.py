# SPDX-FileCopyrightText: 2024 Mixar Authors
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Utility functions for channel image operations.

This module provides helper functions for detecting normal maps from filenames
and getting lists of existing images for selection.
"""

import bpy


def is_normal_map_filename(filename):
    """Check if filename suggests this is a normal map.

    Args:
        filename: Image filename (without extension)

    Returns:
        bool: True if filename suggests normal map
    """
    name_lower = filename.lower()

    # Check for common normal map naming patterns
    normal_patterns = [
        'normal', 'norm', '_nor', '.nor', '_n.',
        '_normal', '_nrm', '_norm', 'normalmap'
    ]

    # Exclude displacement maps that might contain 'normal' word
    exclude_patterns = ['displacement', 'disp', 'height']

    for exclude in exclude_patterns:
        if exclude in name_lower:
            return False

    for pattern in normal_patterns:
        if pattern in name_lower:
            return True

    # Check for suffix patterns
    if name_lower.endswith(('_n', '_nor', '_nrm', '_normal')):
        return True

    return False


def get_existing_images(self, context):
    """Get list of existing images in blend file for enum property.

    Each item carries the image's preview thumbnail so the selector shows a
    small preview beside the name (not just the name).

    Args:
        self: Operator instance
        context: Blender context

    Returns:
        list: List of (identifier, name, description, icon_id, number) tuples.
    """
    from mixar.modules.common.i18n import n_, tip_
    from mixar.modules.common.utils.ui_lists import image_rows
    from ...utils.image_preview_enum import get_image_icon_id

    global _enum_items
    def collect():
        rows = []
        for img in bpy.data.images:
            if img.type not in {'RENDER_RESULT', 'COMPOSITING'}:
                name = img.name
                rows.append((name, name, tip_("Use {name}").format(name=name),
                             get_image_icon_id(img), len(rows)))
        return rows or [("NONE", n_("No Images"), n_("No images available"), 0, 0)]

    # Keep the strings alive even if an unrelated UI read invalidates the cache.
    _enum_items = image_rows("channel_images", collect)
    return _enum_items
