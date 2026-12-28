# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Finding a car's four wheels in plain geometry (numpy, no ``bpy``).

Everything works in the car's own space with ``+Z`` up. ``forward`` and
``left`` are unit vectors there; "along" is a coordinate on ``forward`` and
"across" on ``left``. A wheel seen from the side is a circle, sits low, and
has a partner on the other side: those three facts pick the wheels, whatever
the parts are called.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .wheel_names import CORNERS

UP = np.array([0.0, 0.0, 1.0])
# A wheel's diameter against the car: a kart's is large, a limousine's small.
DIAMETER_TO_HEIGHT = (0.12, 1.05)
DIAMETER_TO_LENGTH = (0.05, 0.5)
# Largest vertex distance from the axle over the half extent: 1 for a circle,
# 1.08 for an octagon, 1.41 for a square.
ROUNDNESS_LIMIT = 1.13
SIDE_RATIO_LIMIT = 0.15  # how far from square the side view's box may be
REAL_LENGTH = (1.2, 14.0)  # metres, a kart to a lorry


@dataclass
class Part:
    """One candidate: an object, or a loose piece of a mesh."""

    key: object
    lo: np.ndarray
    hi: np.ndarray
    roundness: float = 1.0
    vertices: int = 0
    named: bool = False
    members: list = field(default_factory=list)
    inside: list = field(default_factory=list)  # keys of the parts that are in this wheel: its rim, its hub

    @property
    def centre(self) -> np.ndarray:
        return (np.asarray(self.lo, float) + np.asarray(self.hi, float)) / 2

    @property
    def extent(self) -> np.ndarray:
        return np.asarray(self.hi, float) - np.asarray(self.lo, float)


def left_of(forward) -> np.ndarray:
    """The driver's left: ``up x forward``."""
    return np.cross(UP, np.asarray(forward, dtype=float))


def along_across(extent, forward) -> tuple[float, float]:
    """An extent's (length, width) for a car facing ``forward``."""
    extent = np.abs(np.asarray(extent, dtype=float))
    return (float(np.abs(np.asarray(forward)) @ extent), float(np.abs(left_of(forward)) @ extent))


# -- loose pieces ----------------------------------------------------------------


def weld(positions, tolerance: float) -> np.ndarray:
    """One label per vertex, equal for vertices at the same place. Imported
    meshes split vertices along every UV seam; without this a part falls apart
    into its UV islands."""
    positions = np.asarray(positions, dtype=np.float64).reshape(-1, 3)
    if not len(positions):
        return np.zeros(0, dtype=np.int64)
    cells = np.round(positions / max(tolerance, 1e-12)).astype(np.int64)
    _unique, labels = np.unique(cells, axis=0, return_inverse=True)
    return labels.reshape(-1)


def islands(count: int, edges, welded=None) -> np.ndarray:
    """Connected components: a label 0..n-1 per vertex. Vectorised minimum
    propagation with pointer jumping, so a dense mesh takes a few passes."""
    if count == 0:
        return np.zeros(0, dtype=np.int64)
    node = np.arange(count) if welded is None else np.asarray(welded, dtype=np.int64)
    size = int(node.max()) + 1
    parent = np.arange(size)
    edges = np.asarray(edges, dtype=np.int64).reshape(-1, 2)
    if len(edges):
        a, b = node[edges[:, 0]], node[edges[:, 1]]
        while True:
            root_a, root_b = parent[a], parent[b]
            low, high = np.minimum(root_a, root_b), np.maximum(root_a, root_b)
            differs = low != high
            if not differs.any():
                break
            np.minimum.at(parent, high[differs], low[differs])
            while True:
                jumped = parent[parent]
                if np.array_equal(jumped, parent):
                    break
                parent = jumped
    _unique, labels = np.unique(parent[node], return_inverse=True)
    return labels.reshape(-1)


def island_parts(positions, labels, forward) -> list:
    """A ``Part`` per island, with its roundness seen from the side."""
    positions = np.asarray(positions, dtype=np.float64).reshape(-1, 3)
    count = int(labels.max()) + 1 if len(labels) else 0
    if count == 0:
        return []
    lo = np.full((count, 3), np.inf)
    hi = np.full((count, 3), -np.inf)
    for axis in range(3):
        np.minimum.at(lo[:, axis], labels, positions[:, axis])
        np.maximum.at(hi[:, axis], labels, positions[:, axis])
    centre = (lo + hi) / 2
    forward = np.asarray(forward, dtype=float)
    offset = positions - centre[labels]
    distance = np.hypot(offset @ forward, offset @ UP)
    reach = np.zeros(count)
    np.maximum.at(reach, labels, distance)
    half = np.maximum(np.abs((hi - lo) @ np.abs(forward)), (hi - lo) @ UP) / 2
    vertices = np.bincount(labels, minlength=count)
    round_ = np.where(half > 0, reach / np.maximum(half, 1e-12), np.inf)
    return [Part(index, lo[index], hi[index], float(round_[index]), int(vertices[index]),
                 members=[index]) for index in range(count)]


# -- choosing the wheels -----------------------------------------------------------


def upright_disc(part: Part, forward) -> bool:
    """As high as it is long and not much wider: an axle or a frame is not,
    whatever it is called."""
    length, width = along_across(part.extent, forward)
    height = float(part.extent[2])
    diameter = max(length, height)
    return (diameter > 0 and min(length, height) >= (1 - SIDE_RATIO_LIMIT) * diameter
            and width <= diameter * (1.6 if part.named else 1.1))


def looks_like_wheel(part: Part, body_lo, body_hi, forward) -> bool:
    """A low, upright disc of a believable size (``named`` parts get more slack)."""
    if not upright_disc(part, forward):
        return False
    if part.roundness > ROUNDNESS_LIMIT or (part.vertices and part.vertices < 12):
        return False
    length, _width = along_across(part.extent, forward)
    diameter = max(length, float(part.extent[2]))
    body = np.asarray(body_hi, float) - np.asarray(body_lo, float)
    body_length, _ = along_across(body, forward)
    if part.centre[2] > float(body_lo[2]) + 0.55 * float(body[2]):
        return False
    if part.named:
        return True
    low, high = DIAMETER_TO_HEIGHT
    if not low * float(body[2]) <= diameter <= high * float(body[2]):
        return False
    low, high = DIAMETER_TO_LENGTH
    return low * body_length <= diameter <= high * body_length


def one_wheel(parts, whole: Part) -> bool:
    """Whether all of these are parts of one wheel, ``whole``: they share its
    middle. The rule of ``isOneWheel`` in ``game_runtime/src/vehicle/fit.js``."""
    diameter = float(np.sort(whole.extent)[1])  # a wheel's two longer sides are alike
    return all(np.linalg.norm(part.centre - whole.centre) < diameter / 4 for part in parts)


def by_place(parts, taken=()) -> list:
    """One part for every wheel: a tyre, its rim and its hub are the largest of
    them, which notes the others as ``inside``. ``taken``: wheels to begin with."""
    places = list(taken)
    for part in sorted(parts, key=lambda p: -float(p.extent[2])):
        if any(part.key == wheel.key for wheel in taken):
            continue
        home = next((p for p in places if one_wheel([part], p)), None)
        if home is None:
            places.append(part)
        else:
            home.inside.append(part.key)
    return places[len(taken):]


def on_axle(middle, wheel: Part, forward) -> bool:
    """Whether what has this middle is in front of the wheel, on its axle, as a
    cover is and a mudguard is not. The rule of ``addCovers`` in ``fit.js``."""
    offset, radius = np.asarray(middle, float) - wheel.centre, float(wheel.extent[2]) / 2
    return (float(np.hypot(offset @ np.asarray(forward, float), offset[2])) < 0.15 * radius
            and abs(float(offset @ left_of(forward))) < radius)


def _same_place(part: Part, place: Part, forward, left) -> bool:
    """A rim in its tyre, or the second wheel of a twin: one wheel, not two."""
    offset, diameter = part.centre - place.centre, float(place.extent[2])
    return (float(np.hypot(offset @ forward, offset[2])) < 0.3 * diameter
            and abs(float(offset @ left)) < 0.8 * diameter)


def pick_four(parts, body_lo, body_hi, forward) -> dict | None:
    """``{fl, fr, rl, rr}`` parts, chosen by shape and place; None without a
    convincing set. Concentric pieces (tyre, rim, hub) count once, as the
    largest; a vehicle with more axles uses its first and last."""
    forward = np.asarray(forward, dtype=float)
    left = left_of(forward)
    wheels = [p for p in parts if looks_like_wheel(p, body_lo, body_hi, forward)]
    if len(wheels) < 4:
        return None
    wheels.sort(key=lambda p: -float(p.extent[2]))
    places = []
    for part in wheels:
        if not any(_same_place(part, place, forward, left) for place in places):
            places.append(part)
    largest = float(places[0].extent[2])
    places = [p for p in places if p.extent[2] >= 0.55 * largest]
    middle = float((np.asarray(body_lo, float) + np.asarray(body_hi, float)) @ left / 2)
    sides = {"l": [p for p in places if p.centre @ left > middle],
             "r": [p for p in places if p.centre @ left < middle]}
    if len(sides["l"]) < 2 or len(sides["r"]) < 2:
        return None
    chosen = {}
    for side, members in sides.items():
        members.sort(key=lambda p: float(p.centre @ forward))
        chosen["r" + side], chosen["f" + side] = members[0], members[-1]
    base_left = float((chosen["fl"].centre - chosen["rl"].centre) @ forward)
    base_right = float((chosen["fr"].centre - chosen["rr"].centre) @ forward)
    wheelbase = min(base_left, base_right)
    skew = max(abs(float((chosen[a].centre - chosen[b].centre) @ forward))
               for a, b in (("fl", "fr"), ("rl", "rr")))
    if wheelbase < largest or skew > 0.25 * wheelbase:
        return None
    return {corner: chosen[corner] for corner in CORNERS}


def other_wheels(parts, chosen, body_lo, body_hi, forward) -> list:
    """The wheels on the ground beside the ``chosen`` ones, each place once: a
    lorry's further axles, the second tyre of a twin. Not what sits inside a
    wheel, and not a spare, which hangs higher."""
    chosen = list(chosen)
    if not chosen:
        return []
    largest = max(float(p.extent[2]) for p in chosen)
    floor = min(float(p.lo[2]) for p in chosen)
    found = []
    for part in sorted(parts, key=lambda p: -float(p.extent[2])):
        inside = any((part.centre > p.lo).all() and (part.centre < p.hi).all() for p in [*chosen, *found])
        if (not inside and part.extent[2] >= 0.55 * largest and part.lo[2] <= floor + 0.3 * largest
                and (part.named or looks_like_wheel(part, body_lo, body_hi, forward))):
            found.append(part)
    return found


def rolls_on_two_axles(parts, forward) -> bool:
    """Whether these few wheels carry something: a bike's two, a trike's three."""
    if len(parts) < 2:
        return False
    along = [float(p.centre @ np.asarray(forward, dtype=float)) for p in parts]
    return max(along) - min(along) > 0.8 * max(float(p.extent[2]) for p in parts)


def assign_corners(parts, forward) -> dict:
    """Four given wheels -> ``{fl, fr, rl, rr}`` by where they are."""
    forward = np.asarray(forward, dtype=float)
    left = left_of(forward)
    ordered = sorted(parts, key=lambda p: -float(p.centre @ forward))
    result = {}
    for end, pair in (("f", ordered[:2]), ("r", ordered[2:4])):
        pair = sorted(pair, key=lambda p: -float(p.centre @ left))
        result[end + "l"], result[end + "r"] = pair
    return result


def believable(chosen: dict, forward) -> bool:
    """Whether four parts stand like wheels: two axles, a wheel at each end."""
    forward = np.asarray(forward, dtype=float)
    left, size = left_of(forward), max(float(p.extent[2]) for p in chosen.values())
    axles = [float((chosen[f"f{side}"].centre - chosen[f"r{side}"].centre) @ forward) for side in "lr"]
    tracks = [float((chosen[f"{end}l"].centre - chosen[f"{end}r"].centre) @ left) for end in "fr"]
    return size > 0 and min(axles) > 0.8 * size and min(tracks) > 0.5 * size


def named_front(named: dict, forward) -> np.ndarray | None:
    """The front the wheels' NAMES point to (``{corner: Part}``), as a unit
    axis; None when it agrees with ``forward`` or says nothing clear."""
    front = (named["fl"].centre + named["fr"].centre) / 2
    rear = (named["rl"].centre + named["rr"].centre) / 2
    direction = front - rear
    direction[2] = 0.0
    axis = int(np.argmax(np.abs(direction)))
    if abs(direction[axis]) < 1e-6:
        return None
    vector = np.zeros(3)
    vector[axis] = np.sign(direction[axis])
    return None if float(vector @ np.asarray(forward, float)) > 0.5 else vector


def absorb(wheel: Part, parts) -> list:
    """The members of every piece inside a wheel's own space: rim, hub, disc,
    nuts, hubcap. A piece that reaches outside (an axle) stays with the car."""
    margin = 0.04 * float(wheel.extent[2])
    lo, hi = wheel.lo - margin, wheel.hi + margin
    members = []
    for part in parts:
        if (np.asarray(part.lo) >= lo).all() and (np.asarray(part.hi) <= hi).all():
            members.extend(part.members)
    return members


# -- no wheels to find ---------------------------------------------------------------


def virtual_wheels(lo, hi, forward) -> dict:
    """Four believable wheels for a one-piece body: ``{corner: (centre, radius)}``
    from the proportions of a road car (tyre 15% of the length, wheelbase 60%)."""
    forward = np.asarray(forward, dtype=float)
    left = left_of(forward)
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    centre, extent = (lo + hi) / 2, hi - lo
    length, width = along_across(extent, forward)
    radius = max(min(0.075 * length, 0.3 * float(extent[2])), 0.02 * length)
    wheels = {}
    for corner in CORNERS:
        along = 0.3 * length * (1 if corner[0] == "f" else -1)
        across = 0.4 * width * (1 if corner[1] == "l" else -1)
        point = centre + forward * along + left * across
        point[2] = lo[2] + radius
        wheels[corner] = (point, float(radius))
    return wheels


def sanity_warnings(length: float, width: float, height: float, wheel_floor, body_floor, front: str) -> list:
    """Advice from the measured size (pure)."""
    out = []
    low, high = REAL_LENGTH
    if not low <= length <= high:
        out.append(f"The car is {length:.2f} m long: scale it to real size (a car is about 4 m) and run "
                   "setup_vehicle again, or it will not drive like a car.")
    if width > 1.25 * length:
        other = "+X or -X" if front[1] == "Y" else "+Y or -Y"
        out.append(f"The car is wider ({width:.2f} m) than it is long ({length:.2f} m) with its front at {front}: "
                   f"its front is probably {other}.")
    if height > 1.6 * length:
        out.append(f"The car is {height:.2f} m tall and only {length:.2f} m long: check that it stands upright.")
    if wheel_floor is not None and body_floor < wheel_floor - 0.02 * height:
        out.append(f"The body reaches {wheel_floor - body_floor:.2f} m lower than the wheels, so that part of it is "
                   "drawn inside the ground. It still drives: the engine stands it on its wheels and its solid part "
                   "begins above the ground. If it looks wrong, are these all the wheels, in their right places?")
    return out
