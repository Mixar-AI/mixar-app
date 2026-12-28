# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Reading wheels out of object names: ``part_wheel_fl``, ``WheelFrontL``,
``Wheel.FL``, ``wheel_back_left.001``, ``Tire RR``. Pure text.

This is ``game_runtime/src/vehicle/names.js`` line by line: where a vehicle
names no wheels the engine looks for them itself, and what it takes for a wheel
must be one here. ``test_game_schema_mirror.py`` puts the same names to both.
A name is only a claim; ``wheel_geometry`` looks at the shape."""

from __future__ import annotations

import re

CORNERS = ("fl", "fr", "rl", "rr")
_OUTER = {"wheel", "wheels", "tire", "tires", "tyre", "tyres", "whl"}
_WHEEL = _OUTER | {"rim", "rims", "hub", "hubcap"}
# Things with "wheel" in their names that do not roll.
_NOT_WHEEL = {"steering", "steer", "arch", "arches", "well", "wells", "spare", "house", "housing", "base",
              "fender", "guard", "caliper", "calipers", "calliper", "callipers"}
# What is no wheel but may have one: "wheel_axle_f" is an axle, and "axle_2_wheel_l" a wheel on it. The last word says.
_OWNERS = {"axle", "axles", "chair", "barrow"}
# Goes round with a wheel and is never one itself: the engine turns it with the wheel it sits on.
_COVER = {"cover", "covers"}
_COMPACT = {
    "fl": "fl", "lf": "fl", "fr": "fr", "rf": "fr", "rl": "rl", "lr": "rl", "bl": "rl", "lb": "rl",
    "rr": "rr", "br": "rr", "rb": "rr",
}
_ENDS = {"front": "f", "fwd": "f", "forward": "f", "f": "f", "rear": "r", "back": "r", "b": "r"}
_SIDES = {"left": "l", "l": "l", "right": "r", "r": "r"}
_SPLITS = (  # words written as one: "wheelfl", "flwheel", "frontwheel", "frontleft", "leftfront"
    (r"(wheels?|tires?|tyres?)(?=[a-z])", r"\1 "),
    (r"(^|[^a-z])([fblr][fblr])(?=wheel|tire|tyre)", r"\1\2 "),
    (r"(front|rear|back|left|right)(?=wheel|tire|tyre)", r"\1 "),
    (r"(front|rear|back)(?=left|right)", r"\1 "),
    (r"(left|right)(?=front|rear|back)", r"\1 "),
)


def tokens(name: str) -> list:
    """Lower-case words of a name: camel case, separators and digits split."""
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(name))
    text = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", text).lower()
    for pattern, apart in _SPLITS:
        text = re.sub(pattern, apart, text)
    return re.findall(r"[a-z]+", text)


def _of_wheel(words) -> bool:
    last = next((word for word in reversed(words) if word in _WHEEL or word in _OWNERS), None)
    return last in _WHEEL and not _NOT_WHEEL & set(words)


def is_wheel_name(name: str) -> bool:
    words = tokens(name)
    return _of_wheel(words) and not _COVER & set(words)


def is_cover_name(name: str) -> bool:
    """A wheel's cover, "Wheel_Cover_FL": no wheel, whatever its shape."""
    words = tokens(name)
    return _of_wheel(words) and bool(_COVER & set(words))


def corner_of(name: str) -> str | None:
    """``fl`` / ``fr`` / ``rl`` / ``rr`` when the name says so, else None."""
    words = tokens(name)
    at = next((i for i, word in enumerate(words) if word in _WHEEL), None)
    rest = [word for i, word in enumerate(words) if i != at]
    compact = next((_COMPACT[word] for word in rest if word in _COMPACT), None)
    if compact:
        return compact
    end = side = None
    for word in rest:
        if word == "r":
            # The rear if the side is still to come, as in "wheel_r_l"; the right if the end has been said.
            rear = any(other != "r" and other in _SIDES for other in rest) or rest.count("r") == 2
            if end is None and rear:
                end = "r"
            else:
                side = side or "r"
        elif word in _ENDS:
            end = end or _ENDS[word]
        elif word in _SIDES:
            side = side or _SIDES[word]
    return end + side if end and side else None


def is_inner_name(name: str) -> bool:
    """A rim or a hub by name: a wheel only where there is no tyre round it."""
    return is_wheel_name(name) and not set(tokens(name)) & _OUTER


def names_by_corner(names) -> dict | None:
    """``{fl, fr, rl, rr}`` when exactly one name claims each corner. A rim or
    a hub claims one only when the wheels and tyres leave some open."""
    names = list(names)
    for claims in ([name for name in names if not is_inner_name(name)], names):
        found: dict = {}
        for name in claims:
            corner = corner_of(name)
            if corner is not None:
                found.setdefault(corner, []).append(name)
        if len(found) == 4 and all(len(claimed) == 1 for claimed in found.values()):
            return {corner: claimed[0] for corner, claimed in found.items()}
    return None


def rename_advice(hidden) -> str:
    """What to rename so that the engine finds the wheels: ``hidden`` are the
    names that keep it from them."""
    pivots = sorted(name for name in hidden if "steer" in name.lower())
    todo = [(sorted(hidden - {*pivots}), "Wheel_1, Wheel_2 and so on"),
            (pivots, "something without 'steer', like Pivot_1 (it takes a rim there for a steering wheel's)")]
    return ("The engine finds them by name: "
            + " and ".join(f"rename {', '.join(names[:8])} to {to}" for names, to in todo if names)
            + ", then run setup_vehicle again.")
