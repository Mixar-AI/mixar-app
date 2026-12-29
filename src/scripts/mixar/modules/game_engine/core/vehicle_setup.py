# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""``setup_vehicle``: turn whatever car model the scene has into one the
engine can drive.

In order: wheels named by the caller, wheel objects under the car, wheel
objects lying loose beside it (they are parented), wheels that are loose
pieces of one mesh (they are cut out), the two or three wheels of a bike or a
trike, and, when there is nothing to cut, four invisible wheels placed by the
proportions of the body.

The engine drives on four wheels and needs four names to turn the ones a model
has. A model with more or fewer gets ``wheels: null``: the engine then finds
every wheel by its name and turns them all. It also measures a car with wheels
by itself, so ``size`` (the whole car, from the ground to its top) is written
only beside ``wheel_data``, for a car that is all one piece.

The car's own transform is made clean first (upright, scale 1, moved into its
mesh). Everything here is measured along the car's own axes in metres, and
``wheel_data`` is written so, in glTF axes.
"""

from __future__ import annotations

import math

import numpy as np

from . import mesh_access as access
from . import wheel_geometry as geometry
from .coords import axis_vector, gltf_axis, normalise_axis, position, transform_points
from .entities import merged, read_entity, subtree, write_entity
from .params import GameError
from .players import make_player
from .wheel_names import (
    CORNERS, corner_of, is_cover_name, is_inner_name, is_wheel_name, names_by_corner, rename_advice, tokens,
)

PRESETS = ("sport", "rally", "truck", "kart", "arcade")
UPRIGHT = 0.94  # cos 20 degrees: a car parked on a slope is still upright
MAX_SPLIT_VERTICES = 2_000_000


def rigid_frame(matrix) -> tuple[np.ndarray, bool, bool]:
    """``(frame, untilted, unscaled)``: the upright, scale-1 frame a car should
    have, from its world matrix. A lean under 20 degrees is kept (a slope); a
    larger one is an import's leftover rotation, and only the heading stays."""
    matrix = np.asarray(matrix, dtype=float)
    basis = matrix[:3, :3]
    scale = np.linalg.norm(basis, axis=0)
    if not (scale > 1e-9).all():
        raise GameError("The object has a zero scale; give it a real size first.")
    unit = basis / scale
    unscaled = bool(np.abs(scale - 1).max() > 1e-4) or np.linalg.det(basis) < 0
    if np.linalg.det(unit) < 0:
        unit = unit * np.array([-1.0, 1.0, 1.0])
    untilted = unit[2, 2] < UPRIGHT
    if untilted:
        x, y = unit[:, 0], unit[:, 1]
        yaw = (math.atan2(x[1], x[0]) if math.hypot(x[0], x[1]) > 0.5
               else math.atan2(-y[0], y[1]) if math.hypot(y[0], y[1]) > 0.5 else 0.0)
        unit = np.array([[math.cos(yaw), -math.sin(yaw), 0], [math.sin(yaw), math.cos(yaw), 0], [0, 0, 1]])
    frame = np.eye(4)
    frame[:3, :3] = unit
    frame[:3, 3] = matrix[:3, 3]
    return frame, bool(untilted), unscaled


def _clean_root(car, warnings) -> None:
    matrix = np.asarray(access.rows(car.matrix_world))
    frame, untilted, unscaled = rigid_frame(matrix)
    if not (untilted or unscaled):
        return
    advice = access.bake_advice(car)
    if advice:
        scale = np.linalg.norm(matrix[:3, :3], axis=0)
        # The engine copes with a scale that is the same on every axis.
        uneven = scale.max() > 1.01 * scale.min()
        what = " and ".join(w for w, on in (("rotation", untilted), ("uneven scale", uneven)) if on)
        if what:
            warnings.append(f"The {what} of '{car.name}' could not be applied because {advice}. Then run setup_vehicle "
                            "again.")
        return
    access.bake_into_data(car, np.linalg.inv(frame) @ matrix)
    access.refresh()
    if untilted:
        warnings.append(f"'{car.name}' was lying on its side in its own space, so its rotation was applied; "
                        "'front' was read after that. Check that the car drives nose first.")


def _own_axes(car) -> np.ndarray:
    """World to the car's own axes, in metres whatever its scale."""
    return np.linalg.inv(access.unscaled(access.rows(car.matrix_world)))


def _part(obj, inverse, graph, forward, named=False) -> geometry.Part | None:
    """An object with its subtree as one wheel candidate in the car's space."""
    points = access.subtree_points(subtree(obj), inverse, graph)
    if not len(points):
        return None
    part = geometry.island_parts(points, np.zeros(len(points), dtype=np.int64), forward)[0]
    part.key, part.named = obj, named
    return part


def _topmost(objects) -> list:
    chosen = set(objects)

    def inside(obj):
        parent = obj.parent
        while parent is not None:
            if parent in chosen:
                return True
            parent = parent.parent
        return False

    return [obj for obj in objects if not inside(obj)]


def _wheel_objects(objects, measure) -> list:
    """The wheels by name among ``objects`` and under them, found as the engine
    finds them (``findWheels`` in ``game_runtime/src/vehicle/fit.js``): "Wheels"
    holds wheels, "Wheel_FL" is one whatever is in it, and a tyre with its rim
    under it is one, "Steering_FL" or not. A steering wheel's rim is none."""
    found = []

    def walk(obj, steered=False):
        steered = steered or "steer" in obj.name.lower()
        wheel, before = is_wheel_name(obj.name) and not (steered and is_inner_name(obj.name)), len(found)
        cornered = wheel and corner_of(obj.name) is not None
        for child in () if cornered else obj.children:
            walk(child, steered)
        if not wheel:
            return
        inside = found[before:] or ([o for o in obj.children if not is_cover_name(o.name)]
                                    if not cornered and obj.type != 'MESH' else [])
        whole = measure(obj) if inside else None
        del found[before:]
        parts = [part for part in map(measure, inside) if part]
        found.extend([obj] if whole is None or geometry.one_wheel(parts, whole) else inside)

    for obj in objects:
        walk(obj)
    return found


def _hidden_by(wheel, car) -> str:
    """The object whose name keeps the engine from finding this wheel by itself,
    or "". It goes by names, and takes a rim or a hub with no tyre under a
    "steer..." for the steering wheel's."""
    names = [wheel.name]
    while (wheel := wheel.parent) is not None and wheel != car:
        names.append(wheel.name)
    called = [name for name in names if is_wheel_name(name)]
    if not called:
        return names[0]
    steering = [name for name in names if "steer" in name.lower()]
    return steering[-1] if steering and all(map(is_inner_name, called)) else ""


def _choose(parts, lo, hi, forward) -> dict | None:
    """Corners from names when they are complete, else from shape and place."""
    named = [p for p in parts if p.named]
    by_name = names_by_corner([p.key.name for p in named])
    if by_name:
        lookup = {p.key.name: p for p in named}
        return geometry.assign_corners([lookup[name] for name in by_name.values()], forward)
    if len(named) == 4:
        chosen = geometry.assign_corners(named, forward)
        return chosen if geometry.believable(chosen, forward) else None
    return geometry.pick_four(named, lo, hi, forward) if len(named) > 4 else None


def _given_wheels(scene, wheels) -> list:
    if isinstance(wheels, dict):
        wheels = [wheels.get(corner) for corner in CORNERS if wheels.get(corner)]
    if not isinstance(wheels, (list, tuple)) or len(wheels) != 4 or len(set(map(str, wheels))) != 4:
        raise GameError("'wheels' must name four different objects, e.g. "
                        "{\"fl\": \"Wheel.FL\", \"fr\": \"Wheel.FR\", \"rl\": \"Wheel.RL\", \"rr\": \"Wheel.RR\"}. "
                        "Leave it out to let the wheels be found.")
    return [access.find_object(scene, name) for name in wheels]


def _find_objects(scene, car, wheels, inverse, graph, forward) -> tuple[str, dict | None, list]:
    """Wheels that are already objects: ``(method, {corner: Part}, parts)``.
    ``parts`` are all there are, the chosen four among them."""
    under = subtree(car)[1:]
    body = access.bounds(access.subtree_points([car, *under], inverse, graph))
    if body is None:
        raise GameError(f"'{car.name}' has no mesh in it: pass the car's root object.")

    def measure(obj):
        return _part(obj, inverse, graph, forward, True)

    named = [part for part in map(measure, _wheel_objects(car.children, measure)) if part]
    if wheels is not None:
        objects = _given_wheels(scene, wheels)
        if car in objects:
            raise GameError(f"'{car.name}' cannot be one of its own wheels.")
        parts = [measure(obj) for obj in objects]
        empty = [obj.name for obj, part in zip(objects, parts) if part is None]
        if empty:
            raise GameError(f"These wheels have no mesh: {', '.join(empty)}.")
        chosen = geometry.assign_corners(parts, forward)
        return "given", chosen, geometry.other_wheels(geometry.by_place(named, parts), parts, *body, forward)
    named = geometry.by_place(named)
    found = _choose(named, *body, forward)
    solid = [o for o in under if o.type in ('MESH', 'EMPTY') and not is_cover_name(o.name)]
    shaped = [part for part in (_part(o, inverse, graph, forward) for o in solid) if part]
    if _only_rims(found):  # the tyres round them may have other names
        found = geometry.pick_four(shaped, *body, forward) or found
    if found:
        return "children", found, geometry.other_wheels([*named, *shaped], found.values(), *body, forward)
    # Wheels standing beside the body as objects of their own.
    lo, hi = body
    margin = 0.35 * (hi - lo)
    loose = []
    beside = _topmost([o for o in scene.objects if is_wheel_name(o.name) and o not in under and o != car])
    for part in map(measure, _wheel_objects(beside, measure)):
        if part and (part.centre > lo - margin).all() and (part.centre < hi + margin).all():
            loose.append(part)
    loose = geometry.by_place(loose)
    lo = np.min([lo, *(p.lo for p in loose)], axis=0)
    hi = np.max([hi, *(p.hi for p in loose)], axis=0)
    if len(loose) >= 4:
        found = _choose(loose, lo, hi, forward)
        if found:
            return "attached", found, geometry.other_wheels([*loose, *named], found.values(), lo, hi, forward)
    few = [part for part in named or loose if geometry.upright_disc(part, forward)]
    return "children" if named else "attached", None, few


def _only_rims(found) -> bool:
    """No four wheels yet, or four that are rims and hubs by name."""
    return not found or all(is_inner_name(part.key.name) for part in found.values())


def _split(car, inverse, graph, forward, warnings) -> dict | None:
    """Cut wheels that are loose pieces of a mesh; ``{corner: object}``, with
    the numbers 5, 6, ... for the wheels of a lorry's further axles. Empty when
    they are there but cannot be cut."""
    objects = subtree(car)
    body = access.bounds(access.subtree_points(objects, inverse, graph))
    meshes = [o for o in objects if o.type == 'MESH' and 0 < len(o.data.vertices) <= MAX_SPLIT_VERTICES]
    meshes.sort(key=lambda o: (not is_wheel_name(o.name), -len(o.data.vertices)))
    for obj in meshes:
        local = access.points_of(obj.data)
        points = transform_points(inverse @ np.asarray(access.rows(obj.matrix_world)), local)
        tolerance = 1e-5 * float(np.linalg.norm(points.max(0) - points.min(0)))
        labels = geometry.islands(len(points), access.edges_of(obj.data), geometry.weld(points, tolerance))
        parts = geometry.island_parts(points, labels, forward)
        found = geometry.pick_four(parts, *body, forward)
        if found is None:
            continue
        blocker = access.split_blocker(obj)
        if blocker:
            warnings.append(f"The wheels in '{obj.name}' could not be separated: {blocker}.")
            return {}
        more = geometry.other_wheels(parts, found.values(), *body, forward)
        # A name the engine reads as a wheel, whatever the car is called.
        stem = f"{car.name}_wheel" if is_wheel_name(f"{car.name}_wheel") else "wheel"
        pieces = {}
        for corner, part in [*found.items(), *enumerate(more, 5)]:
            mask = np.isin(labels, geometry.absorb(part, parts))
            # The tyre's own centre: a hub that sticks out must not move the axle.
            tyre = local[np.isin(labels, part.members)]
            pieces[corner] = (f"{stem}_{corner}", mask, (tyre.min(0) + tyre.max(0)) / 2)
        return access.cut_out(obj, pieces, car)
    return None


def _centre_origin(wheel, graph, warnings) -> None:
    """Put a wheel's origin on its axle, or it would orbit instead of spin."""
    inverse = np.linalg.inv(np.asarray(access.rows(wheel.matrix_world)))
    found = access.bounds(access.subtree_points(subtree(wheel), inverse, graph))
    if found is None:
        return
    centre, extent = (found[0] + found[1]) / 2, found[1] - found[0]
    if np.abs(centre).max() <= 0.02 * float(extent.max()):
        return
    blocker = access.bake_blocker(wheel)
    if blocker:
        warnings.append(f"The origin of wheel '{wheel.name}' is not on its axle and could not be moved because "
                        f"{blocker}: it will wobble.")
        return
    shift = np.eye(4)
    shift[:3, 3] = -centre
    access.bake_into_data(wheel, shift)


def _gather_wheel_parts(scene, car, wheels, inverse, graph, forward) -> list:
    """Hang every rim, hub or nut that is an object of its own on the wheel it
    sits in, and a cover on the wheel it is in front of, so it turns with the
    tyre. Returns the names moved."""
    taken = {car} | {o for part in wheels for o in subtree(part.key)}
    moved = []
    for obj in list(scene.objects):
        if obj in taken or {"caliper", "calliper"} & set(tokens(obj.name)):
            continue
        box = access.quick_bounds(obj, inverse)
        if box is None:
            continue
        middle, cover = (box[0] + box[1]) / 2, is_cover_name(obj.name)
        for part in wheels:
            if part.key in subtree(obj):
                continue
            if not (cover and geometry.on_axle(middle, part, forward)):
                if not ((middle > part.lo) & (middle < part.hi)).all():
                    continue
                margin = 0.04 * float(part.extent[2])
                low, high = access.bounds(access.subtree_points([obj], inverse, graph))
                if (low < part.lo - margin).any() or (high > part.hi + margin).any():
                    break
            access.attach(obj, part.key)
            moved.append(obj.name)
            break
    return moved


def _leftover_parts(scene, car, lo, hi, inverse) -> list:
    """Objects standing inside the car that would stay behind when it drives."""
    under, found = set(subtree(car)), []
    margin = 0.03 * (hi - lo)
    for obj in scene.objects:
        box = None if obj in under else access.quick_bounds(obj, inverse)
        if box and (box[0] >= lo - margin).all() and (box[1] <= hi + margin).all():
            found.append(obj.name)
    return found


def _root_with_wheels(car, warnings):
    """The asset's root, when the caller named one part of it (the body beside
    its wheels under one Empty)."""
    def wheels_under(obj):
        inverse, graph = _own_axes(obj), access.depsgraph()
        return len(_wheel_objects(obj.children, lambda o: _part(o, inverse, graph, axis_vector("-Y"))))

    if wheels_under(car) > 1:
        return car
    root = car.parent
    while root is not None:
        if wheels_under(root) >= 4:
            warnings.append(f"'{car.name}' is one part of '{root.name}': the vehicle was set on '{root.name}'.")
            return root
        root = root.parent
    return car


def _clear_physics(car) -> None:
    """A vehicle owns its rigid body: a static one left on it, or on any part
    (``setup_world`` may have run first), would nail it to the ground."""
    for obj in subtree(car):
        data = read_entity(obj)
        if any(kind in data["components"] for kind in ("body", "character")):
            data["components"].pop("body", None)
            data["components"].pop("character", None)
            write_entity(obj, data)


def setup_vehicle(scene, name, wheels=None, front="-Y", preset="sport", tune=None, player=True) -> dict:
    axis = normalise_axis(front)
    if axis is None or axis[1] == "Z":
        raise GameError(f"'front' is '{front}'; use +X, -X, +Y or -Y, the way the car's nose points in its own space.")
    if preset not in PRESETS:
        raise GameError(f"'preset' is '{preset}'; use one of {', '.join(PRESETS)}.")
    if tune is not None and not isinstance(tune, dict):
        raise GameError("'tune' must be an object of overrides, e.g. {\"mass\": 1200}.")
    access.object_mode()
    access.refresh()
    car, warnings = access.find_object(scene, name), []
    if car.type not in ('MESH', 'EMPTY', 'ARMATURE'):
        raise GameError(f"'{car.name}' is a {car.type.lower()} object, not a car model.")
    if wheels is None:
        car = _root_with_wheels(car, warnings)
    _clean_root(car, warnings)
    forward, graph = axis_vector(axis), access.depsgraph()
    inverse = _own_axes(car)

    method, found, parts = _find_objects(scene, car, wheels, inverse, graph, forward)
    corners, more = {}, []  # the four the car stands on, and every other wheel
    cut = _split(car, inverse, graph, forward, warnings) if _only_rims(found) else None
    if cut == {}:
        found, parts = None, []  # on its rims alone the car would sink in up to them
    if cut:
        method = "split"
        corners, more = {c: cut[c] for c in CORNERS}, [obj for key, obj in cut.items() if key not in CORNERS]
        access.refresh()
        graph = access.depsgraph()
        _join(scene, car, [_part(obj, inverse, graph, forward) for obj in cut.values()], inverse, graph, forward)
    elif found:
        corners, more = {corner: found[corner].key for corner in CORNERS}, [part.key for part in parts]
        _join(scene, car, [*found.values(), *parts], inverse, graph, forward)
        by_name = names_by_corner([w.name for w in corners.values()])
        if by_name:
            lookup = {p.key.name: p for p in found.values()}
            hint = geometry.named_front({c: lookup[n] for c, n in by_name.items()}, forward)
            if hint is not None:
                named = next(a for a in ("+X", "-X", "+Y", "-Y") if axis_vector(a) @ hint > 0.5)
                warnings.append(f"The wheels' names say the car's front is {named}, not {axis}: if it drives "
                                f"backwards, run setup_vehicle again with front='{named}'.")
    else:  # a bike or a trike, or no wheels at all
        hidden = {name for part in parts if (name := _hidden_by(part.key, car))}
        seen = [part for part in parts if not _hidden_by(part.key, car)]
        if geometry.rolls_on_two_axles(seen, forward):
            more = [part.key for part in seen]
            _join(scene, car, seen, inverse, graph, forward)
        else:
            method = "virtual"
            found_some = hidden and geometry.rolls_on_two_axles(parts, forward)
            why = (f"The wheels cannot be used yet. {rename_advice(hidden)}" if found_some else
                   "No separate wheels were found; for real ones, make them separate objects.")
            warnings.append(f"{why} Four invisible wheels hold the car up: it drives, but the wheels you see will not "
                            "spin or steer.")
    access.refresh()
    graph = access.depsgraph()
    for wheel in (*corners.values(), *more):
        _centre_origin(wheel, graph, warnings)
    access.refresh()
    if corners and more and not _all_by_name(car, method, corners, more, warnings):
        more = []
    return _write(scene, car, axis, method, corners, more, preset, tune, player, warnings)


def _join(scene, car, wheels, inverse, graph, forward) -> None:
    """Every wheel under the car, and the loose parts of each under it."""
    under = set(subtree(car))
    for part in wheels:
        if part.key not in under:
            access.attach(part.key, car)
        for obj in part.inside:
            access.attach(obj, part.key)
    access.refresh()
    _gather_wheel_parts(scene, car, wheels, inverse, graph, forward)


def _all_by_name(car, method, corners, more, warnings) -> bool:
    """Whether the engine can be left to find more than four wheels by itself.
    If not it is given the four, and the others stand still."""
    others = ", ".join(sorted(wheel.name for wheel in more)[:8])
    if method == "given":
        warnings.append(f"The car has more wheels than the four in 'wheels', and these will not turn: {others}. Leave "
                        "'wheels' out to have every wheel found.")
        return False
    hidden = {name for wheel in (*corners.values(), *more) if (name := _hidden_by(wheel, car))}
    if hidden:
        warnings.append(f"The car has more than four wheels, and these will not turn: {others}. {rename_advice(hidden)}")
    return not hidden


def _write(scene, car, axis, method, corners, more, preset, tune, player, warnings) -> dict:
    """``corners``: the four wheel objects, or none; ``more``: the others. With
    any others the engine is to find them all, so none is named."""
    forward, graph, inverse = axis_vector(axis), access.depsgraph(), _own_axes(car)
    wheels = [*corners.values(), *more]
    parts = [_part(obj, inverse, graph, forward) for obj in wheels]
    wheel_tree = {o for wheel in wheels for o in subtree(wheel)}
    whole = access.bounds(access.subtree_points(subtree(car), inverse, graph))
    body = access.bounds(access.subtree_points([o for o in subtree(car) if o not in wheel_tree],
                                               inverse, graph)) or whole
    vehicle = {
        "controls": "player" if player else "none", "forward": gltf_axis(axis), "preset": preset,
        "wheels": {corner: corners[corner].name for corner in CORNERS} if corners and not more else None,
        "wheel_data": None, "size": None, **({"tune": tune} if tune else {}),
    }
    if wheels:
        centres, radii = [p.centre for p in parts], [float(p.extent[2]) / 2 for p in parts]
    else:
        virtual = geometry.virtual_wheels(*body, forward)
        centres, radii = ([virtual[c][i] for c in CORNERS] for i in (0, 1))
        vehicle["wheel_data"] = [
            {**dict(zip("xyz", position(centre))), "radius": round(radius, 4), "front": corner[0] == "f"}
            for corner, centre, radius in zip(CORNERS, centres, radii)]
    floor = min(float(centre[2]) - radius for centre, radius in zip(centres, radii))
    length, width = geometry.along_across(body[1] - body[0], forward)
    height = float(body[1][2]) - floor
    size = {"width": round(width, 4), "height": round(height, 4), "length": round(length, 4)}
    if not wheels:
        vehicle["size"] = size
    warnings += geometry.sanity_warnings(length, width, height, floor if wheels else None, float(body[0][2]), axis)
    left_behind = _leftover_parts(scene, car, *whole, inverse)
    if left_behind:
        warnings.append(f"These objects stand inside the car but are not its children, so they will stay behind when "
                        f"it drives: {', '.join(left_behind[:8])}. Parent them to '{car.name}'.")
    _clear_physics(car)
    data = merged(read_entity(car), components={"vehicle": vehicle})
    write_entity(car, data)
    if player:
        warnings += make_player(scene, car)
    along = [float(centre @ forward) for centre in centres]
    across = [float(centre @ geometry.left_of(forward)) for centre in centres]
    return {
        "object": car.name, "method": method, "wheels": vehicle["wheels"], "wheel_count": len(wheels), "front": axis,
        "forward": vehicle["forward"], "size": size, "wheel_radius": round(sum(radii) / len(radii), 4),
        "wheelbase": round(max(along) - min(along), 3), "track": round(max(across) - min(across), 3),
        "component": data["components"]["vehicle"], "warnings": warnings,
    }
