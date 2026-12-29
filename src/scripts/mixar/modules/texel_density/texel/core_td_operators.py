# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

import bpy
from datetime import datetime
import numpy as np

from . import utils


def find_image_editor_area(context):
	"""Find IMAGE_EDITOR area, preferably in MIXAR_UV mode"""
	if not context.screen:
		return None
	# First try to find IMAGE_EDITOR in MIXAR_UV mode
	for area in context.screen.areas:
		if area.type == 'IMAGE_EDITOR':
			sima = area.spaces.active
			if sima and hasattr(sima, 'mode') and sima.mode == 'MIXAR_UV':
				return area
	# Fallback to any IMAGE_EDITOR
	for area in context.screen.areas:
		if area.type == 'IMAGE_EDITOR':
			return area
	return None


def is_image_editor_context(context):
	"""Check if current context has IMAGE_EDITOR area active"""
	if context.area and context.area.type == 'IMAGE_EDITOR':
		return True
	# Also check if we can find an IMAGE_EDITOR area
	return find_image_editor_area(context) is not None


def _selected_faces(mesh, uv_selection):
	selected = np.empty(len(mesh.polygons), dtype=np.bool_)
	mesh.polygons.foreach_get("select", selected)
	if not uv_selection or not selected.any():
		return selected

	# Blender 5.3 stores UV vertex selection per corner on leaving Edit Mode.
	# Reduce over contiguous polygon loops without rebuilding the entire BMesh.
	attr = mesh.attributes.get(".uv_select_vert")
	if attr is None:
		return np.zeros_like(selected)
	corners = np.empty(len(mesh.loops), dtype=np.bool_)
	attr.data.foreach_get("value", corners)
	starts = np.empty(len(selected), dtype=np.int32)
	mesh.polygons.foreach_get("loop_start", starts)
	return selected & np.logical_and.reduceat(corners, starts)


# Calculate TD for selected polygons
class TexelDensityCheck(bpy.types.Operator):
	"""Calculate TD for selected objects/faces"""
	bl_idname = "texel_density.check"
	bl_label = "Calculate TD"
	bl_options = {'REGISTER', 'UNDO'}

	@classmethod
	def poll(cls, context):
		# execute() leaves and re-enters the active object's mode; Blender can't enter a mode on an object hidden in viewports.
		if not bpy.ops.object.mode_set.poll():
			return False
		if context.active_object.hide_viewport:
			cls.poll_message_set("Active object is hidden in viewports")
			return False
		return True

	def execute(self, context):
		start_time = datetime.now()
		td = context.scene.td
		
		active = context.active_object
		if active is None:
			return {"CANCELLED"}

		editing = active.mode == 'EDIT'
		objects = list(context.objects_in_mode if editing else context.selected_objects) or [active]
		only_selected = editing and td.selected_faces
		uv_selection = (only_selected and not context.scene.tool_settings.use_uv_select_sync
						and find_image_editor_area(context) is not None)
		tdcore = utils.get_tdcore_wrapper()
		area = weighted = 0.0
		# Flush edits once. Reading each mesh directly avoids deselecting every
		# object and changing the active object for every row in a multi-edit.
		if editing:
			bpy.ops.object.mode_set(mode='OBJECT')
		try:
			for obj in objects:
				if (obj.type != 'MESH' or not obj.data.uv_layers or not obj.data.polygons
						or not obj.is_editable or (obj.override_library and obj.override_library.is_system_override)):
					continue
				selection = None
				if only_selected:
					selection = _selected_faces(obj.data, uv_selection)
					if not selection.any():
						continue
				rows = utils.calculate_td_area_array(obj, tdcore)
				if selection is not None:
					rows = rows[selection]
				area += rows[:, 1].sum(dtype=np.float64)
				weighted += np.sum(rows[:, 0] * rows[:, 1], dtype=np.float64)
		finally:
			if editing:
				bpy.ops.object.mode_set(mode='EDIT')

		if area > 0:
			td.uv_space = '%.4f' % (area * 100)
			td.density = '%.3f' % (weighted / area)
		else:
			self.report({'INFO'}, "No Faces Selected or UV Area is Very Small")
			td.uv_space = '0'
			td.density = '0'

		utils.print_execution_time("Calculate TD", start_time)
		return {'FINISHED'}


# Set TD
class TexelDensitySet(bpy.types.Operator):
	"""Sets texel density for selected UV islands based on target value"""
	bl_idname = "texel_density.set"
	bl_label = "Set TD"
	bl_options = {'REGISTER', 'UNDO'}

	def execute(self, context):
		start_time = datetime.now()
		td = context.scene.td
		start_active_obj = context.active_object
		
		if start_active_obj is None:
			return {"CANCELLED"}
		
		img_area = find_image_editor_area(context)
		if not img_area:
			self.report({'ERROR'}, "No IMAGE_EDITOR area found")
			return {'CANCELLED'}

		start_mode = context.object.mode
		need_select_again_obj = list(context.selected_objects)
		start_selected_obj = list(context.objects_in_mode if start_mode == 'EDIT' else need_select_again_obj)
		if not start_selected_obj:
			start_selected_obj = [start_active_obj]

		density_new_value = 0.0

		# Parse input TD value
		if td.density_set not in {"Double", "Half"}:
			try:
				density_new_value = float(td.density_set)
			except Exception:
				self.report({'INFO'}, "Density value is wrong")
				return {'CANCELLED'}

		bpy.ops.object.mode_set(mode='OBJECT')

		for obj in start_selected_obj:
			if obj.type != 'MESH' or len(obj.data.uv_layers) == 0 or len(obj.data.polygons) == 0:
				continue

			bpy.ops.object.select_all(action='DESELECT')
			context.view_layer.objects.active = obj
			obj.select_set(True)

			mesh_data = obj.data
			start_selected_faces = np.array([
					p.index for p in mesh_data.polygons if p.select
				], dtype=np.int32)

			bpy.ops.object.mode_set(mode='EDIT')

			start_sync_selection = context.scene.tool_settings.use_uv_select_sync

			# UV Editor setup - get cursor location before context override
			uv_areas = [a for a in context.screen.areas if a.type == 'IMAGE_EDITOR' and a.ui_type == 'UV']
			flag_uv_area_exists = bool(uv_areas)
			ie_cursor_loc = uv_areas[0].spaces.active.cursor_location.copy() if flag_uv_area_exists else (0, 0)

			# Get the window region and space_data for the IMAGE_EDITOR area (needed for proper context)
			img_region = None
			for region in img_area.regions:
				if region.type == 'WINDOW':
					img_region = region
					break
			
			img_space_data = img_area.spaces.active

			# Use context override for IMAGE_EDITOR operations (like UV editor operators)
			# Include space_data in override to ensure proper context (like bake operators do)
			override_dict = {'area': img_area, 'space_data': img_space_data}
			if img_region:
				override_dict['region'] = img_region
			
			with context.temp_override(**override_dict):
				# Check if we're in IMAGE_EDITOR and sync selection if needed
				if not start_sync_selection:
					utils.sync_uv_selection()

				if start_mode == 'OBJECT' or not td.selected_faces:
					bpy.ops.mesh.reveal()
					bpy.ops.mesh.select_all(action='SELECT')

				# Access space_data through context (inside override)
				sima = context.space_data
				if sima.image and sima.image.name == 'Render Result':
					sima.image = None

				# Preserve original mode (MIXAR_UV or UV) - don't change it
				start_space_mode = sima.mode
				# Only set to UV if it's not already in a UV editing mode
				if sima.mode not in ('UV', 'MIXAR_UV'):
					sima.mode = 'UV'

				start_cursor_loc = sima.cursor_location.copy()
				start_pivot_mode = sima.pivot_point

				# Set pivot anchor if needed
				if td.rescale_anchor != 'SELECTION':
					sima.pivot_point = 'CURSOR'

				cursor_locations = {
					'UV_CENTER': (0.5, 0.5),
					'UV_LEFT_TOP': (0, 1),
					'UV_LEFT_BOTTOM': (0, 0),
					'UV_RIGHT_TOP': (1, 1),
					'UV_RIGHT_BOTTOM': (1, 0),
					'2D_CURSOR': ie_cursor_loc
				}
				if td.rescale_anchor in cursor_locations:
					bpy.ops.uv.cursor_set(location=cursor_locations[td.rescale_anchor])

				if (start_mode == 'OBJECT' or not td.selected_faces) and not context.scene.tool_settings.use_uv_select_sync:
					# With selected_faces enabled and sync off, sync_uv_selection
					# already transferred the 3D face selection to UV — selecting
					# everything here would rescale the entire UV map instead
					bpy.ops.uv.select_all(action='SELECT')

				# Set sync to False for operations (like original addon)
				context.scene.tool_settings.use_uv_select_sync = False

				if td.set_method == 'EACH':
					bpy.ops.uv.average_islands_scale()

				bpy.ops.texel_density.check()

				try:
					density_current_value = float(td.density)
					if density_current_value < 0.0001:
						density_current_value = 0.0001
				except Exception:
					density_current_value = 1.0

				if td.density_set == "Double":
					scale_fac = 2.0
				elif td.density_set == "Half":
					scale_fac = 0.5
				else:
					scale_fac = density_new_value / density_current_value

				bpy.ops.transform.resize(value=(scale_fac, scale_fac, 1))

				# Restore sync selection
				context.scene.tool_settings.use_uv_select_sync = start_sync_selection

				# Restore cursor and pivot
				bpy.ops.uv.cursor_set(location=start_cursor_loc)
				sima.pivot_point = start_pivot_mode
				
				# Restore original space mode (preserve MIXAR_UV if it was that)
				sima.mode = start_space_mode

			# Restore UV Editor UI type for any changed areas
			for area in uv_areas:
				area.ui_type = 'UV'

			# Restore face selection
			bpy.ops.mesh.select_all(action='DESELECT')
			bpy.ops.object.mode_set(mode='OBJECT')
			for face_id in start_selected_faces:
				mesh_data.polygons[face_id].select = True

		# Restore original selection and mode
		bpy.ops.object.select_all(action='DESELECT')
		for obj in need_select_again_obj:
			obj.select_set(True)

		context.view_layer.objects.active = start_active_obj
		if start_mode == 'EDIT':
			bpy.ops.object.mode_set(mode='EDIT')

		# Final TD check
		bpy.ops.texel_density.check()
		utils.print_execution_time("Set TD", start_time)
		return {'FINISHED'}


classes = (
	TexelDensityCheck,
	TexelDensitySet,
)


def register():
	for cls in classes:
		bpy.utils.register_class(cls)


def unregister():
	for cls in reversed(classes):
		bpy.utils.unregister_class(cls)
