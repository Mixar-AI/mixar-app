# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Finding a car's wheels by name and by shape, outside Blender."""

import numpy as np
import pytest

from mixar.modules.game_engine.core import coords
from mixar.modules.game_engine.core.wheel_geometry import (
    Part, absorb, assign_corners, island_parts, islands, left_of, named_front, pick_four,
    virtual_wheels, weld,
)
from mixar.modules.game_engine.core.wheel_names import corner_of, is_wheel_name, names_by_corner

FRONT = coords.axis_vector("-Y")


def disc(centre, radius, width, axis=0, segments=24):
    """A cylinder lying on ``axis`` as (vertices, edges)."""
    angles = np.linspace(0, 2 * np.pi, segments, endpoint=False)
    points = np.zeros((segments * 2, 3))
    others = [a for a in range(3) if a != axis]
    for side in (0, 1):
        ring = points[side * segments:(side + 1) * segments]
        ring[:, axis] = (side - 0.5) * width
        ring[:, others[0]] = radius * np.cos(angles)
        ring[:, others[1]] = radius * np.sin(angles)
    edges = [(s * segments + i, s * segments + (i + 1) % segments) for s in (0, 1)
             for i in range(segments)] + [(i, segments + i) for i in range(segments)]
    return points + np.asarray(centre, float), np.array(edges)


def box(lo, hi):
    corners = coords.box_corners(lo, hi)
    edges = [(i, j) for i in range(8) for j in range(i + 1, 8)
             if np.count_nonzero(corners[i] != corners[j]) == 1]
    return corners, np.array(edges)


def join(pieces):
    points, edges, offset = [], [], 0
    for p, e in pieces:
        points.append(p)
        edges.append(e + offset)
        offset += len(p)
    return np.vstack(points), np.vstack(edges)


# A 4.2 m car facing -Y; the driver's left is +X.
CENTRES = {"fl": (0.8, -1.3, 0.33), "fr": (-0.8, -1.3, 0.33),
           "rl": (0.8, 1.25, 0.33), "rr": (-0.8, 1.25, 0.33)}


def car(extra=()):
    pieces = [box((-0.9, -2.1, 0.3), (0.9, 2.1, 1.4))]
    for corner in ("rr", "fl", "fr", "rl"):
        pieces.append(disc(CENTRES[corner], 0.33, 0.22))
        pieces.append(disc(CENTRES[corner], 0.2, 0.18))  # the rim, its own island
    return join([*pieces, *extra])


def parts_of(points, edges):
    labels = islands(len(points), edges, weld(points, 1e-5))
    return island_parts(points, labels, FRONT)


# -- names -------------------------------------------------------------------------


@pytest.mark.parametrize("name, corner", [
    ("part_wheel_fl", "fl"), ("WheelFrontL", "fl"), ("wheel_fl", "fl"), ("Wheel.FL", "fl"),
    ("wheel_back_left.001", "rl"), ("Tire RR", "rr"), ("FrontRightWheel", "fr"), ("wheelFL", "fl"),
    ("RearRight_tyre", "rr"), ("wheel_r_f", "fr"), ("wheel_r_r", "rr"), ("wheel_l_r", "rl"),
    ("Wheel_BR", "rr"), ("FL_Wheel", "fl"), ("wheel.001", None), ("Wheel", None),
])
def test_corner_from_a_name(name, corner):
    assert corner_of(name) == corner
    assert is_wheel_name(name)


@pytest.mark.parametrize("name", ["Steering Wheel", "steering_wheel", "WheelArch_FL", "wheel_well.L",
                                  "Body", "Wheelbase", "SpareWheel", "Headlight_FL", "wheelbarrow", "Wheelchair",
                                  "Wheel_Axle_F", "Wheel_Caliper_FL", "Wheel_Cover_FL"])
def test_what_is_not_a_road_wheel(name):
    assert not is_wheel_name(name)


@pytest.mark.parametrize("name", ["Axle_2_Wheel_L", "Wheelchair_Wheel_FL", "wheelbarrow_wheel"])
def test_a_wheel_named_after_what_it_is_on(name):
    assert is_wheel_name(name)


def test_names_by_corner_needs_each_corner_once():
    names = ["part_wheel_rr", "part_wheel_fl", "part_wheel_fr", "part_wheel_rl"]
    assert names_by_corner(names) == {c: f"part_wheel_{c}" for c in ("fl", "fr", "rl", "rr")}
    assert names_by_corner(names[:3]) is None
    assert names_by_corner([*names, "Wheel.FL"]) is None
    rims = [f"Rim_{c}" for c in ("fl", "fr", "rl", "rr")]  # they claim no corner a wheel has
    assert names_by_corner([*rims, *names]) == names_by_corner(names)
    assert names_by_corner([*rims, *names[:3]]) is None and names_by_corner(rims)["rl"] == "Rim_rl"


# -- loose pieces ------------------------------------------------------------------


def test_islands_separates_pieces_and_joins_split_seams():
    a, edges_a = box((0, 0, 0), (1, 1, 1))
    b, edges_b = box((5, 0, 0), (6, 1, 1))
    points, edges = join([(a, edges_a), (b, edges_b)])
    labels = islands(len(points), edges)
    assert len(set(labels[:8])) == 1 and len(set(labels)) == 2
    # A chain of split vertices (a UV seam) is one piece once welded.
    chain = np.array([[0, 0, 0], [1, 0, 0], [1, 0, 0], [2, 0, 0.0]])
    split = np.array([[0, 1], [2, 3]])
    assert len(set(islands(4, split))) == 2
    assert len(set(islands(4, split, weld(chain, 1e-5)))) == 1
    assert islands(0, []).shape == (0,)


def test_islands_handles_long_chains():
    count = 5000
    order = np.random.default_rng(3).permutation(count)
    edges = np.stack([order[:-1], order[1:]], axis=1)
    assert set(islands(count, edges)) == {0}


# -- shape -------------------------------------------------------------------------


def test_left_is_the_drivers_left():
    assert left_of(FRONT) == pytest.approx([1, 0, 0])  # facing -Y, +X is on the left
    assert left_of(coords.axis_vector("+Y")) == pytest.approx([-1, 0, 0])


def test_the_four_tyres_of_a_one_piece_car():
    points, edges = car()
    parts = parts_of(points, edges)
    assert len(parts) == 9
    wheels = pick_four(parts, points.min(0), points.max(0), FRONT)
    for corner, part in wheels.items():
        assert part.centre == pytest.approx(CENTRES[corner], abs=1e-6), corner
        assert part.extent[2] == pytest.approx(0.66)  # the tyre, not the rim
        assert len(absorb(part, parts)) == 2  # its rim comes with it


def test_facing_the_other_way_swaps_front_and_left():
    points, edges = car()
    parts = island_parts(points, islands(len(points), edges), coords.axis_vector("+Y"))
    wheels = pick_four(parts, points.min(0), points.max(0), coords.axis_vector("+Y"))
    assert wheels["fl"].centre == pytest.approx(CENTRES["rr"])


def test_headlights_steering_wheel_and_spare_are_not_wheels():
    extra = [disc((0.6, -2.1, 0.7), 0.12, 0.05, axis=1), disc((0.4, -0.3, 1.0), 0.18, 0.03, axis=1),
             disc((0.0, 2.2, 0.8), 0.33, 0.2, axis=1)]
    points, edges = car(extra)
    wheels = pick_four(parts_of(points, edges), points.min(0), points.max(0), FRONT)
    assert wheels["rl"].centre == pytest.approx(CENTRES["rl"])


def test_a_six_wheeler_uses_its_first_and_last_axles():
    extra = [disc((0.8, 0.5, 0.33), 0.33, 0.22), disc((-0.8, 0.5, 0.33), 0.33, 0.22)]
    points, edges = car(extra)
    wheels = pick_four(parts_of(points, edges), points.min(0), points.max(0), FRONT)
    assert wheels["rr"].centre[1] == pytest.approx(1.25) and wheels["fr"].centre[1] == pytest.approx(-1.3)


def test_no_wheels_in_a_box_or_a_bicycle():
    points, edges = box((-1, -2, 0), (1, 2, 1))
    assert pick_four(parts_of(points, edges), points.min(0), points.max(0), FRONT) is None
    points, edges = join([box((-0.1, -0.9, 0.3), (0.1, 0.9, 1.0)), disc((0, -0.6, 0.35), 0.35, 0.05),
                          disc((0, 0.6, 0.35), 0.35, 0.05)])
    assert pick_four(parts_of(points, edges), points.min(0), points.max(0), FRONT) is None


def test_four_square_posts_are_not_wheels():
    legs = [box((x - 0.3, y - 0.3, 0), (x + 0.3, y + 0.3, 0.6)) for x in (-0.8, 0.8) for y in (-1.3, 1.3)]
    points, edges = join([box((-0.9, -2, 0.6), (0.9, 2, 1.4)), *legs])
    assert pick_four(parts_of(points, edges), points.min(0), points.max(0), FRONT) is None


def _wheel_part(corner, name=None):
    centre = np.array(CENTRES[corner])
    return Part(name or corner, centre - 0.33, centre + 0.33)


def test_corners_come_from_position():
    parts = [_wheel_part(c) for c in ("rr", "fr", "rl", "fl")]
    assert {k: p.key for k, p in assign_corners(parts, FRONT).items()} == {
        "fl": "fl", "fr": "fr", "rl": "rl", "rr": "rr"}


def test_wheel_names_reveal_a_wrong_front():
    named = {c: _wheel_part(c) for c in CENTRES}
    assert named_front(named, FRONT) is None
    assert named_front(named, coords.axis_vector("+Y")) == pytest.approx(FRONT)


def test_virtual_wheels_sit_inside_the_body_on_its_floor():
    lo, hi = np.array([-0.9, -2.1, 0.1]), np.array([0.9, 2.1, 1.5])
    wheels = virtual_wheels(lo, hi, FRONT)
    centre, radius = wheels["fl"]
    assert radius == pytest.approx(0.315)
    assert centre == pytest.approx([0.72, -1.26, 0.1 + radius])
    assert all(((c - r >= lo - 1e-9) | (np.arange(3) == 0)).all() for c, r in wheels.values())
    # Facing +X the length and width swap.
    sideways = virtual_wheels([-2.1, -0.9, 0], [2.1, 0.9, 1.4], coords.axis_vector("+X"))
    assert sideways["fl"][0][:2] == pytest.approx([1.26, 0.72])
