# SPDX-FileCopyrightText: 2024 Mixar Authors
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Export operators for baked channels and textures.

This module provides operators to export baked channel images and mesh map
textures to disk via the file browser.
"""

import os

import bpy
from bpy.props import EnumProperty, StringProperty
from bpy_extras.io_utils import ExportHelper

from mixar.modules.common.analytics.export_events import capture_export
from mixar.modules.common.i18n import iface_, rpt_

from ....core.bake.texture_export import save_baked_image, save_baked_set

from ....core.node.node_utils import get_active_mpaint_node
from ....utils.bake_constants import (
    EXPORT_FORMAT_EXTENSIONS,
    EXPORT_FILE_FORMAT_ITEMS,
)
from ....utils.bake_utils import sanitize_filename


def _capture_export(context, export_format, success, **extra):
    try:
        capture_export(context, export_format=export_format, success=success, extra=extra)
    except Exception:
        pass


def _initial_directory():
    # The file selector splits filepath into directory and filename. Without
    # the separator the name of the starting folder follows every navigation.
    folder = os.path.dirname(bpy.data.filepath) if bpy.data.filepath else os.path.expanduser("~")
    return os.path.join(folder, "")


def _get_baked_channel_images(mp, tree):
    """Get list of baked channel images.

    Args:
        mp: MPaint property group
        tree: Node tree

    Returns:
        list: List of tuples (channel, image)
    """
    baked_channels = []
    for ch in mp.channels:
        baked_node = tree.nodes.get(ch.baked)
        if baked_node and baked_node.image:
            baked_channels.append((ch, baked_node.image))
    return baked_channels


def _get_baked_mesh_map_images():
    """Get list of baked mesh map images.

    Returns:
        list: List of baked mesh map images
    """
    baked_images = []
    for image in bpy.data.images:
        bi = image.m_bake_info
        if bi.is_baked and not bi.is_baked_channel:
            baked_images.append(image)
    return baked_images


# =============================================================================
# EXPORT SINGLE BAKED CHANNEL
# =============================================================================

class MExportBakedChannel(bpy.types.Operator, ExportHelper):
    """Export a single baked channel image to file"""

    bl_idname = "wm.m_export_baked_channel"
    bl_label = "Export Baked Channel"
    bl_description = "Export this baked channel image to a file"
    bl_options = {"REGISTER"}

    # ExportHelper properties
    filename_ext = ".png"
    filter_glob: StringProperty(
        default="*.png;*.exr;*.tiff;*.tif;*.jpg;*.jpeg",
        options={'HIDDEN'}
    )

    # Custom properties
    channel_name: StringProperty(
        name="Channel Name",
        description="Name of the channel to export",
        default=""
    )

    file_format: EnumProperty(
        name="Format",
        description="File format for export",
        items=EXPORT_FILE_FORMAT_ITEMS,
        default='PNG'
    )

    @classmethod
    def poll(cls, context):
        return get_active_mpaint_node() is not None

    def invoke(self, context, event):
        # Set default filename from channel name
        if self.channel_name:
            ext = EXPORT_FORMAT_EXTENSIONS.get(self.file_format, '.png')
            self.filepath = f"{self.channel_name}{ext}"

        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def check(self, context):
        """Update file extension when format changes."""
        change_ext = False
        filepath = self.filepath
        new_ext = EXPORT_FORMAT_EXTENSIONS.get(self.file_format, '.png')

        if filepath:
            # Remove old extension
            for ext in EXPORT_FORMAT_EXTENSIONS.values():
                if filepath.lower().endswith(ext):
                    filepath = filepath[:-len(ext)]
                    break

            # Add new extension
            filepath = filepath + new_ext

            if filepath != self.filepath:
                self.filepath = filepath
                change_ext = True

        return change_ext

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "file_format")

    def execute(self, context):
        node = get_active_mpaint_node()
        if not node:
            self.report({'ERROR'}, "No active Mixar node found")
            return {'CANCELLED'}

        mp = node.node_tree.mp
        tree = node.node_tree

        # Find the channel and its baked image
        for ch in mp.channels:
            if ch.name == self.channel_name:
                baked_node = tree.nodes.get(ch.baked)
                if baked_node and baked_node.image:
                    image = baked_node.image

                    if save_baked_image(image, self.filepath, self.file_format):
                        self.report({'INFO'}, rpt_("Exported '{name}' to {path}").format(name=self.channel_name, path=self.filepath))
                        _capture_export(context, "BAKED_CHANNEL", True, file_format=self.file_format)
                        return {'FINISHED'}
                    else:
                        self.report({'ERROR'}, rpt_("Failed to export '{name}'").format(name=self.channel_name))
                        _capture_export(context, "BAKED_CHANNEL", False, file_format=self.file_format)
                        return {'CANCELLED'}

        self.report({'ERROR'}, rpt_("Channel '{name}' not found or not baked").format(name=self.channel_name))
        return {'CANCELLED'}


# =============================================================================
# EXPORT ALL BAKED CHANNELS
# =============================================================================

class MExportAllBakedChannels(bpy.types.Operator, ExportHelper):
    """Export all baked channel images to a directory"""

    bl_idname = "wm.m_export_all_baked_channels"
    bl_label = "Export All Baked Channels"
    bl_description = "Export all baked channel images to a folder"
    bl_options = {"REGISTER"}

    # Use directory selection
    filename_ext = ""
    use_filter_folder = True

    filepath: StringProperty(subtype='FILE_PATH', options={'HIDDEN', 'SKIP_SAVE'})

    file_format: EnumProperty(
        name="Format",
        description="File format for export",
        items=EXPORT_FILE_FORMAT_ITEMS,
        default='PNG'
    )

    @classmethod
    def poll(cls, context):
        node = get_active_mpaint_node()
        if not node:
            return False
        mp = node.node_tree.mp
        tree = node.node_tree
        # Check if there are any baked channels
        for ch in mp.channels:
            baked_node = tree.nodes.get(ch.baked)
            if baked_node and baked_node.image:
                return True
        return False

    def invoke(self, context, event):
        self.filepath = _initial_directory()

        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "file_format")

        # Show preview of what will be exported
        node = get_active_mpaint_node()
        if node:
            mp = node.node_tree.mp
            tree = node.node_tree
            baked = _get_baked_channel_images(mp, tree)

            if baked:
                box = layout.box()
                box.label(text=iface_("Will export {count} channel(s):").format(count=len(baked)), icon='INFO', translate=False)
                col = box.column(align=True)
                col.scale_y = 0.8
                for ch, img in baked:
                    col.label(text=f"  {ch.name}")

    def execute(self, context):
        node = get_active_mpaint_node()
        if not node:
            self.report({'ERROR'}, "No active Mixar node found")
            return {'CANCELLED'}

        mp = node.node_tree.mp
        tree = node.node_tree

        # Get directory from filepath
        directory = self.filepath
        if os.path.isfile(directory):
            directory = os.path.dirname(directory)

        # Ensure directory exists
        if not os.path.exists(directory):
            try:
                os.makedirs(directory)
            except OSError as e:
                self.report({'ERROR'}, rpt_("Cannot create directory: {error}").format(error=e))
                _capture_export(context, "BAKED_CHANNELS_ALL", False, file_format=self.file_format, image_count=0)
                return {'CANCELLED'}

        baked_channels = _get_baked_channel_images(mp, tree)
        ext = EXPORT_FORMAT_EXTENSIONS.get(self.file_format, '.png')

        exported_count = save_baked_set(
            ((ch.name, image) for ch, image in baked_channels), directory, ext, self.file_format)

        if exported_count > 0:
            self.report({'INFO'}, rpt_("Exported {count} channel(s) to {path}").format(count=exported_count, path=directory))
            _capture_export(context, "BAKED_CHANNELS_ALL", True, file_format=self.file_format, image_count=exported_count)
            return {'FINISHED'}
        else:
            self.report({'WARNING'}, "No channels were exported")
            _capture_export(context, "BAKED_CHANNELS_ALL", False, file_format=self.file_format, image_count=0)
            return {'CANCELLED'}


# =============================================================================
# EXPORT SINGLE BAKED TEXTURE (MESH MAP)
# =============================================================================

class MExportBakedTexture(bpy.types.Operator, ExportHelper):
    """Export a single baked texture/mesh map image to file"""

    bl_idname = "wm.m_export_baked_texture"
    bl_label = "Export Baked Texture"
    bl_description = "Export this baked texture image to a file"
    bl_options = {"REGISTER"}

    # ExportHelper properties
    filename_ext = ".png"
    filter_glob: StringProperty(
        default="*.png;*.exr;*.tiff;*.tif;*.jpg;*.jpeg",
        options={'HIDDEN'}
    )

    # Custom properties
    image_name: StringProperty(
        name="Image Name",
        description="Name of the image to export",
        default=""
    )

    file_format: EnumProperty(
        name="Format",
        description="File format for export",
        items=EXPORT_FILE_FORMAT_ITEMS,
        default='PNG'
    )

    @classmethod
    def poll(cls, context):
        return get_active_mpaint_node() is not None

    def invoke(self, context, event):
        # Set default filename from image name
        if self.image_name:
            ext = EXPORT_FORMAT_EXTENSIONS.get(self.file_format, '.png')
            # Sanitize image name for safe filename
            clean_name = sanitize_filename(self.image_name)
            self.filepath = f"{clean_name}{ext}"

        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def check(self, context):
        """Update file extension when format changes."""
        change_ext = False
        filepath = self.filepath
        new_ext = EXPORT_FORMAT_EXTENSIONS.get(self.file_format, '.png')

        if filepath:
            # Remove old extension
            for ext in EXPORT_FORMAT_EXTENSIONS.values():
                if filepath.lower().endswith(ext):
                    filepath = filepath[:-len(ext)]
                    break

            # Add new extension
            filepath = filepath + new_ext

            if filepath != self.filepath:
                self.filepath = filepath
                change_ext = True

        return change_ext

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "file_format")

    def execute(self, context):
        image = bpy.data.images.get(self.image_name)
        if not image:
            self.report({'ERROR'}, rpt_("Image '{name}' not found").format(name=self.image_name))
            return {'CANCELLED'}

        if save_baked_image(image, self.filepath, self.file_format):
            self.report({'INFO'}, rpt_("Exported '{name}' to {path}").format(name=self.image_name, path=self.filepath))
            _capture_export(context, "BAKED_TEXTURE", True, file_format=self.file_format)
            return {'FINISHED'}
        else:
            self.report({'ERROR'}, rpt_("Failed to export '{name}'").format(name=self.image_name))
            _capture_export(context, "BAKED_TEXTURE", False, file_format=self.file_format)
            return {'CANCELLED'}


# =============================================================================
# EXPORT ALL BAKED TEXTURES (MESH MAPS)
# =============================================================================

class MExportAllBakedTextures(bpy.types.Operator, ExportHelper):
    """Export all baked texture/mesh map images to a directory"""

    bl_idname = "wm.m_export_all_baked_textures"
    bl_label = "Export All Baked Textures"
    bl_description = "Export all baked texture images to a folder"
    bl_options = {"REGISTER"}

    # Use directory selection
    filename_ext = ""
    use_filter_folder = True

    filepath: StringProperty(subtype='FILE_PATH', options={'HIDDEN', 'SKIP_SAVE'})

    file_format: EnumProperty(
        name="Format",
        description="File format for export",
        items=EXPORT_FILE_FORMAT_ITEMS,
        default='PNG'
    )

    @classmethod
    def poll(cls, context):
        # Check if there are any baked mesh map images
        baked_images = _get_baked_mesh_map_images()
        return len(baked_images) > 0

    def invoke(self, context, event):
        self.filepath = _initial_directory()

        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "file_format")

        # Show preview of what will be exported
        baked_images = _get_baked_mesh_map_images()
        if baked_images:
            box = layout.box()
            box.label(text=iface_("Will export {count} texture(s):").format(count=len(baked_images)), icon='INFO', translate=False)
            col = box.column(align=True)
            col.scale_y = 0.8
            for img in baked_images:
                col.label(text=f"  {img.name}")

    def execute(self, context):
        # Get directory from filepath
        directory = self.filepath
        if os.path.isfile(directory):
            directory = os.path.dirname(directory)

        # Ensure directory exists
        if not os.path.exists(directory):
            try:
                os.makedirs(directory)
            except OSError as e:
                self.report({'ERROR'}, rpt_("Cannot create directory: {error}").format(error=e))
                _capture_export(context, "BAKED_TEXTURES_ALL", False, file_format=self.file_format, image_count=0)
                return {'CANCELLED'}

        baked_images = _get_baked_mesh_map_images()
        ext = EXPORT_FORMAT_EXTENSIONS.get(self.file_format, '.png')

        exported_count = save_baked_set(
            ((image.name, image) for image in baked_images), directory, ext, self.file_format)

        if exported_count > 0:
            self.report({'INFO'}, rpt_("Exported {count} texture(s) to {path}").format(count=exported_count, path=directory))
            _capture_export(context, "BAKED_TEXTURES_ALL", True, file_format=self.file_format, image_count=exported_count)
            return {'FINISHED'}
        else:
            self.report({'WARNING'}, "No textures were exported")
            _capture_export(context, "BAKED_TEXTURES_ALL", False, file_format=self.file_format, image_count=0)
            return {'CANCELLED'}


# =============================================================================
# REGISTRATION
# =============================================================================

classes = (
    MExportBakedChannel,
    MExportAllBakedChannels,
    MExportBakedTexture,
    MExportAllBakedTextures,
)
