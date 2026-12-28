# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""A playtest's samples as plain facts, for an agent to read first.

Everything here is computed from what the page reported; nothing is guessed.
Space is glTF's: metres, Y up. A position the page sent as ``null`` was not a
number any more, which is a broken simulation and is said so.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence

_STILL = 0.25       # metres: less than this over a whole playtest is not a move (a coin bobs in place)
_FELL = 5.0         # metres below the start
_AXES = {"+x": (1, 0, 0), "-x": (-1, 0, 0), "+z": (0, 0, 1), "-z": (0, 0, -1)}
#: Vars the rules keep that change on their own.
_CLOCK_VARS = frozenset({"time"})


def summarise(result: Dict[str, Any], entity_defs: Optional[Dict[str, Any]] = None) -> List[str]:
    """Facts about a merged ``run`` result; ``entity_defs``: id -> manifest components."""
    samples = [s for s in result.get("samples") or [] if isinstance(s, dict)]
    player = result.get("player")
    facts: List[str] = []
    if player and samples:
        facts += _player(str(player), samples, (entity_defs or {}).get(player) or {}, result.get("top_speed_kmh"))
    elif not player:
        facts.append("The game has no player to follow: read the state, the vars and what moved")
    facts += _others(result, player)
    facts += _state(result)
    facts += _vars(samples)
    facts += _aims(result)
    facts += _events(result.get("events") or [])
    facts += _physics(result)
    facts += _errors(result.get("errors") or [])
    return facts


def _vector(value: Any, size: int) -> Optional[List[float]]:
    if isinstance(value, (list, tuple)) and len(value) == size and all(
            isinstance(part, (int, float)) and math.isfinite(part) for part in value):
        return [float(part) for part in value]
    return None


def rotate(q: Sequence[float], v: Sequence[float]) -> List[float]:
    """``v`` turned by the quaternion ``[x, y, z, w]``."""
    x, y, z, w = q
    tx, ty, tz = 2 * (y * v[2] - z * v[1]), 2 * (z * v[0] - x * v[2]), 2 * (x * v[1] - y * v[0])
    return [v[0] + w * tx + y * tz - z * ty, v[1] + w * ty + z * tx - x * tz, v[2] + w * tz + x * ty - y * tx]


def _place(position: Sequence[float]) -> str:
    return "[" + ", ".join(f"{part:.1f}" for part in position) + "]"


def _player(player: str, samples: List[dict], components: Dict[str, Any], top_speed: Any) -> List[str]:
    views = [s["entities"][player] for s in samples
             if isinstance(s.get("entities"), dict) and isinstance(s["entities"].get(player), dict)]
    if not views:
        return [f"{player} was not in the game while it was played"]
    places = [_vector(view.get("position"), 3) for view in views]
    if any(place is None for place in places):
        return [f"{player}'s position stopped being a number: the simulation broke "
                "(look for a zero size, a zero mass or a script that divides by zero)"]
    first, last = places[0], places[-1]
    step = [b - a for a, b in zip(first, last)]
    flat = math.hypot(step[0], step[2])
    path = sum(math.dist(a, b) for a, b in zip(places, places[1:]))
    reach = max(math.hypot(place[0] - first[0], place[2] - first[2]) for place in places)
    drop = first[1] - min(place[1] for place in places)
    rise = max(place[1] for place in places) - max(first[1], last[1])
    speeds = [abs(view["speed_kmh"]) if _is_number(view.get("speed_kmh")) else abs(view["speed"]) * 3.6
              for view in views if _is_number(view.get("speed_kmh")) or _is_number(view.get("speed"))]
    ending = f", {speeds[-1]:.0f} km/h at the end" if speeds else ""
    if _is_number(top_speed):
        speeds.append(top_speed)  # measured on every frame, not only at the samples
    facts = []
    if path < _STILL:
        facts.append(f"{player} did not move (it stayed at {_place(last)})")
    elif reach < _STILL:
        facts.append(f"{player} did not move across the ground, only up or down: "
                     f"from {_place(first)} to {_place(last)}")
    else:
        text = f"{player} moved {flat:.1f} m{_direction(views[0], step, flat, components)}"
        if path > flat * 1.2 + 1:
            text += f" along a path of {path:.1f} m"
        text += f", from {_place(first)} to {_place(last)}"
        if speeds:
            text += f", top speed {max(speeds):.0f} km/h{ending}"
        facts.append(text)
    if drop > _FELL:
        facts.append(f"{player} went {drop:.1f} m below where it started: it may have fallen through or off the ground")
    if rise > _STILL:  # a jump or a ramp; the samples may have missed the very top
        facts.append(f"{player} was at least {rise:.1f} m up in the air on the way")
    facts += _attitude(player, views, components)
    return facts


def _direction(view: dict, step: List[float], flat: float, components: Dict[str, Any]) -> str:
    """Where it went, seen from how it stood at the start. Only a vehicle has a front."""
    rotation = _vector(view.get("rotation"), 4)
    vehicle = components.get("vehicle")
    if rotation is None or vehicle is None or flat < _STILL:
        return ""
    front = vehicle.get("forward", "+z") if isinstance(vehicle, dict) else "+z"
    ahead = rotate(rotation, _AXES.get(front, _AXES["+z"]))
    size = math.hypot(ahead[0], ahead[2])
    if size < 1e-6:
        return ""
    along = (step[0] * ahead[0] + step[2] * ahead[2]) / size
    if along > 0.7 * flat:
        return " forward"
    if along < -0.7 * flat:
        return " backward"
    # Ahead is +z, up is +y: the left hand points at +x.
    left = (step[0] * ahead[2] - step[2] * ahead[0]) / size
    return " to its left" if left > 0 else " to its right"


def _attitude(player: str, views: List[dict], components: Dict[str, Any]) -> List[str]:
    last = views[-1]
    facts = []
    rotation = _vector(last.get("rotation"), 4)
    if rotation is not None and ("vehicle" in components or "speed_kmh" in last):
        up = rotate(rotation, (0, 1, 0))[1]
        tilt = math.degrees(math.acos(max(-1.0, min(1.0, up))))
        if tilt < 30:
            facts.append(f"{player} is upright")
        elif tilt > 120:
            facts.append(f"{player} is upside down")
        else:
            facts.append(f"{player} is tilted {tilt:.0f} degrees")
    grounded = [view["grounded"] for view in views if view.get("grounded") is not None]
    if grounded and not any(grounded):
        facts.append(f"{player} never touched the ground")
    elif grounded and not grounded[-1]:
        facts.append(f"{player} is in the air at the end")
    return facts


def _others(result: Dict[str, Any], player: Any) -> List[str]:
    moved = [item for item in result.get("moved") or [] if isinstance(item, dict) and item.get("id") != player]
    broken = [str(item["id"]) for item in moved if item.get("distance") is None]
    fine = [f"{item['id']} ({item['distance']:.1f} m)" for item in moved
            if _is_number(item.get("distance")) and item["distance"] >= _STILL]
    facts = []
    if broken:
        facts.append(f"The position of {', '.join(broken[:4])} is not a number any more: the simulation broke")
    if fine:
        facts.append("Also moved: " + ", ".join(fine[:5]) + (f" and {len(fine) - 5} more" if len(fine) > 5 else ""))
    return facts


def _state(result: Dict[str, Any]) -> List[str]:
    state = (result.get("final") or {}).get("state")
    facts = []
    if state:
        facts.append(f"state: {state}")
    played = result.get("seconds")
    if result.get("stopped") == "too_slow":
        facts.append(f"The game is too slow here: only {played:.1f} s of it could be played")
    elif result.get("stopped") in ("won", "lost") and _is_number(played):
        facts.append(f"The game was {result['stopped']} after {played:.1f} s; later steps were not played")
    if result.get("countdown"):
        facts.append(f"A countdown held the controls for {result['countdown']:.1f} s before the first step")
    return facts


def _vars(samples: List[dict]) -> List[str]:
    if len(samples) < 2:
        return []
    before, after = samples[0].get("vars") or {}, samples[-1].get("vars") or {}
    changed = [f"{name} {before.get(name, 0)} -> {value}" for name, value in after.items()
               if name not in _CLOCK_VARS and value != before.get(name, 0)]
    return ["vars: " + ", ".join(changed[:8])] if changed else []


def _aims(result: Dict[str, Any]) -> List[str]:
    """Where the steps aimed at something and it was not there to hit, and what the game itself picked last."""
    facts: List[str] = []
    for seen in result.get("aims") or []:
        if not isinstance(seen, dict) or not isinstance(seen.get("aim"), str):
            continue
        name, under, when = seen["aim"], seen.get("under"), f"at {seen.get('t') or 0:.1f} s"
        if seen.get("missing"):
            facts.append(f"Nothing was called {name} {when}, so the steps aimed at nothing")
        elif not seen.get("visible"):
            facts.append(f"{name} was out of the picture or switched off {when}, when the steps aimed at it")
        elif under is None:
            facts.append(f"Nothing is drawn at the middle of {name}: {when} the aim went past it. Aim at a place [x, y] instead")
        elif under != name:
            facts.append(f"{under} was in front of {name} {when}, when the steps aimed at it")
    pick = (((result.get("final") or {}).get("systems") or {}).get("camera") or {}).get("pick")
    if isinstance(pick, dict):
        far = f", {pick['distance']:.1f} m away" if pick.get("entity") and _is_number(pick.get("distance")) else ""
        facts.append(f"last pick: {pick.get('entity') or 'nothing'}{far}")
    return list(dict.fromkeys(facts))[-6:]


def _events(events: List[dict]) -> List[str]:
    counts: Dict[str, int] = {}
    for event in events:
        name = event.get("event") if isinstance(event, dict) else None
        if name in ("collected", "checkpoint", "lap", "respawn"):
            counts[name] = counts.get(name, 0) + 1
    words = {"collected": "collected", "checkpoint": "checkpoints passed", "lap": "laps done", "respawn": "respawns"}
    facts = [", ".join(f"{words[name]}: {count}" for name, count in counts.items())] if counts else []
    hardest = max((event.get("impulse") or 0 for event in events
                   if isinstance(event, dict) and event.get("event") == "collision"), default=0)
    if hardest:
        facts.append(f"hardest collision: impulse {hardest:.0f}")
    return facts


def _physics(result: Dict[str, Any]) -> List[str]:
    """What the physics system itself found odd while the game loaded."""
    physics = ((result.get("final") or {}).get("systems") or {}).get("physics") or {}
    return [f"Physics: {str(warning)[:240]}" for warning in (physics.get("warnings") or [])[:4]]


def _errors(errors: List[dict]) -> List[str]:
    if not errors:
        return ["no errors"]
    first = errors[0]
    where = f" (in {first['where']})" if first.get("where") else ""
    return [f"{len(errors)} error{'s' if len(errors) != 1 else ''}; first: {first.get('message', '')[:200]}{where}"]


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
