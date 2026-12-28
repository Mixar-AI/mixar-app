<!-- SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited -->
<!-- SPDX-License-Identifier: GPL-3.0-or-later -->

# Texel density

Calculate TD weights face densities by UV area. The mesh and UV calculations
use Blender’s loop triangles, so concave polygons follow the same tessellation
in both spaces. Geometry includes the object’s world scale and shear. UV
areas are unsigned per triangle so mirrored islands count. Custom rectangular
textures use the geometric mean of width and height.

Calculation reads selected meshes without changing the active object or object
selection. In Edit Mode it flushes changes once and restores the mode even on
failure. With Selected Faces enabled and UV sync off in the UV editor, only
selected faces whose UV corners are all selected contribute.

Automatic recalculation waits for 300 ms of quiet after a texture-size edit.
It only runs in the originating scene with an available Calculate TD operator.
Both registration paths remove the timer and gradient callback on teardown.
