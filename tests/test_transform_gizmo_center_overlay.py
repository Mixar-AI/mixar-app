# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Median Move pivot after subdividing a cube with a distant origin (#2221)."""

from ctypes import c_float
from pathlib import Path
import unittest


SOURCE = (Path(__file__).resolve().parents[1] /
          "src/source/blender/editors/transform/transform_gizmo_3d.cc")


class GizmoCenterTest(unittest.TestCase):
    def test_dense_selection_stays_inside_cube(self):
        # 99 cuts per edge. Bound the old sum for ANY vertex iteration order
        # by summing the smallest and largest possible x at every step.
        count = 6 * 100**2 + 2
        for x in (12344, 12346):
            sparse = dense = 0.0
            for i in range(count):
                dense = c_float(dense + x).value
                if i < 8:
                    sparse = dense
            self.assertEqual(sparse / 8, x)
            self.assertGreater(dense / count, 12346)

        # Both the draw refresh and the direct pivot query must narrow only
        # after division, before transforming the local center to world space.
        source = SOURCE.read_text()
        for accumulator, target in (("center_sum", "tbounds->center"),
                                    ("co_sum", "r_pivot_pos")):
            self.assertIn(f"double3 {accumulator}(0.0);", source)
            self.assertIn(f"{accumulator} += double3(co);", source)
            self.assertIn(f"copy_v3_v3({target}, float3({accumulator} / double(totsel)));",
                          source)


if __name__ == "__main__":
    unittest.main()
