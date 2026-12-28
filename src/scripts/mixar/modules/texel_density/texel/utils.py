# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

import bpy
import bmesh
import colorsys
from datetime import datetime
import os
import ctypes
import ctypes.util
import numpy as np
import sys
import math
from collections import defaultdict

from ..core.areas import density_rows, face_areas
from .cpp_interface import TDCoreWrapper, resolve_calculation_backend
# get_addon_props function moved here to avoid circular imports

def sync_uv_selection():
	mesh = bpy.context.active_object.data
	bm = bmesh.from_edit_mesh(mesh)
	bm.faces.ensure_lookup_table()
	uv_layer = bm.loops.layers.uv.active
	td = bpy.context.scene.td

	version = bpy.app.version

	uv_selected_faces = []

	for face in bm.faces:
		if face.select:
			if version < (5, 0, 0):
				if all(loop[uv_layer].select for loop in face.loops):
					uv_selected_faces.append(face.index)
			else:
				if all(loop.uv_select_vert for loop in face.loops):
					uv_selected_faces.append(face.index)

	for face in bm.faces:
		for loop in face.loops:
			if version < (5, 0, 0):
				loop[uv_layer].select = False
			else:
				loop.uv_select_vert = False

	for face_id in uv_selected_faces:
		for loop in bm.faces[face_id].loops:
			if version < (5, 0, 0):
				loop[uv_layer].select = True
			else:
				loop.uv_select_vert = True

	for face in bm.faces:
		face.select_set(not td.selected_faces)

	for face_id in uv_selected_faces:
		bm.faces[face_id].select_set(True)

	bmesh.update_edit_mesh(mesh)


def calculate_geometry_areas(obj):
	return face_areas(obj)[0].tolist()


def calculate_td_area_array(obj, tdcore):
	"""Calculate an object without selecting it or switching modes."""
	td = bpy.context.scene.td
	width, height = get_texture_resolution()
	scale = math.sqrt(width * height) / (100 * bpy.context.scene.unit_settings.scale_length)
	mesh = obj.data
	uv_layer = mesh.uv_layers.active.uv
	uvs = np.empty(len(uv_layer) * 2, dtype=np.float32)
	uv_layer.foreach_get("vector", uvs)

	if tdcore is None or not tdcore.lib:
		world, uv = face_areas(obj, uvs)
		return density_rows(world, uv, scale, td.units)

	areas = face_areas(obj)[0].astype(np.float32)
	vertex_counts = np.empty(len(mesh.polygons), dtype=np.int32)
	mesh.polygons.foreach_get("loop_total", vertex_counts)
	result = np.zeros((len(mesh.polygons), 2), dtype=np.float32)
	tdcore.lib.CalculateTDAreaArray(
		uvs.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
		uvs.size,
		areas.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
		vertex_counts.ctypes.data_as(ctypes.POINTER(ctypes.c_int)),
		areas.size,
		scale,
		int(td.units),
		result.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
	)
	return result


def calculate_td_area_to_list(tdcore):
	"""List interface for the selection and vertex-colour operators."""
	obj = bpy.context.active_object
	mode = obj.mode
	if mode != 'OBJECT':
		bpy.ops.object.mode_set(mode='OBJECT')
	try:
		return calculate_td_area_array(obj, tdcore).tolist()
	finally:
		if mode != 'OBJECT':
			bpy.ops.object.mode_set(mode=mode)


def get_texture_resolution():
	td = bpy.context.scene.td

	if td.texture_size != 'CUSTOM':
		try:
			res = int(td.texture_size)
			return res, res
		except Exception as e:
			print(f"[WARNING] Failed convert Texture Size to int {e}")
			return 1024, 1024

	try:
		texture_resolution_x = int(td.custom_width)
	except Exception as e:
		print(f"[WARNING] Failed convert Texture Size X to int {e}")
		td['custom_width'] = '1024'
		texture_resolution_x = 1024

	try:
		texture_resolution_y = int(td.custom_height)
	except Exception as e:
		print(f"[WARNING] Failed convert Texture Size Y to int {e}")
		td['custom_height'] = '1024'
		texture_resolution_y = 1024

	if texture_resolution_x < 1 or texture_resolution_y < 1:
		td['custom_width'] = '1024'
		td['custom_height'] = '1024'
		return 1024, 1024

	return texture_resolution_x, texture_resolution_y


# Value by range to Color gradient by hue
def value_to_color(values, range_min, range_max, tdcore):
	td = bpy.context.scene.td
	backend = resolve_calculation_backend(get_preferences().calculation_backend)

	result = []

	if backend == 'CPP' and tdcore.lib:
		# Results Buffer (values count * RGBA (4 floats))
		result_cpp = np.zeros(len(values) * 4, dtype=np.float32)
		values_np = np.array(values, dtype=np.float32)

		# Call function from Library
		tdcore.lib.ValueToColor(
			values_np.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
			len(values),
			ctypes.c_float(range_min),
			ctypes.c_float(range_max),
			result_cpp.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
		)

		result = [tuple(result_cpp[i:i + 4]) for i in range(0, len(result_cpp), 4)]
	else:
		for value in values:
			# Remap value to range 0.0 - 1.0
			remapped_value = 0.5

			if abs(range_max - range_min) > 0.001:
				remapped_value = saturate((value - range_min) / (range_max - range_min))

			# Calculate hue and get color
			hue = (1 - remapped_value) * 0.67
			r, g, b = colorsys.hsv_to_rgb(hue, 1, 1)

			result.append((r, g, b, 1))

	return result


# UV corners of one vertex this close are the same point, as in Blender's Select Linked
UV_CONNECT_LIMIT = 0.0001


# Get list of islands: faces joined by the UV corners they share at a vertex.
# Reads the mesh, so the active object must be in Object Mode
def get_uv_islands():
	mesh = bpy.context.active_object.data
	face_count = len(mesh.polygons)
	loop_count = len(mesh.loops)

	uvs = np.empty(loop_count * 2, dtype=np.float32)
	mesh.uv_layers.active.uv.foreach_get("vector", uvs)
	loop_vertex = np.empty(loop_count, dtype=np.int32)
	mesh.attributes[".corner_vert"].data.foreach_get("value", loop_vertex)
	loop_total = np.empty(face_count, dtype=np.int32)
	mesh.polygons.foreach_get("loop_total", loop_total)
	loop_face = np.repeat(np.arange(face_count), loop_total)

	parent = list(range(face_count))

	def find(face):
		while parent[face] != face:
			parent[face] = parent[parent[face]]
			face = parent[face]
		return face

	# Last corner first: near misses are measured from the same corner as in Blender
	points = defaultdict(list)
	corners = zip(loop_face[::-1].tolist(), loop_vertex[::-1].tolist(), uvs[::-2].tolist(), uvs[-2::-2].tolist())
	for face, vertex, v, u in corners:
		for point_u, point_v, point_face in points[vertex]:
			if abs(u - point_u) <= UV_CONNECT_LIMIT and abs(v - point_v) <= UV_CONNECT_LIMIT:
				parent[find(face)] = find(point_face)
				break
		else:
			points[vertex].append((u, v, face))

	islands = defaultdict(list)
	for face in range(face_count):
		islands[find(face)].append(face)

	return list(islands.values())


def saturate(val):
	return max(min(val, 1), 0)


# Execution Time
def print_execution_time(function_name, start_time):
	td = bpy.context.scene.td

	if td.debug:
		finish_time = datetime.now()
		execution_time = finish_time - start_time
		seconds = (execution_time.total_seconds())
		milliseconds = round(seconds * 1000)
		print(function_name + " finished in " + str(seconds) + "s (" + str(milliseconds) + "ms)")


def get_addon_props(context=None):
	"""Get the addon properties from the current scene"""
	if context is None:
		context = bpy.context
	return context.scene.td_addon_props


def get_preferences():
	"""Get the addon properties from the current scene"""
	return get_addon_props()


def get_tdcore_wrapper():
	"""Return a TDCoreWrapper when the native backend is usable, else None"""
	if resolve_calculation_backend(get_preferences().calculation_backend) == 'CPP':
		return TDCoreWrapper()
	return None