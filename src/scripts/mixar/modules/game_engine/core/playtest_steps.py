# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The steps of a playtest, checked and made regular before anything starts."""

from __future__ import annotations

import difflib
import json
import math
import re
from typing import Any, Dict, Iterable, List, Tuple

#: The engine's standard actions (docs/modules/game-engine.md, section 4).
STANDARD_ACTIONS = (
    "throttle", "brake", "steer", "move_x", "move_y", "look_x", "look_y",
    "handbrake", "jump", "run", "interact", "fire", "reset", "camera", "pause",
)
MAX_STEPS = 40
MAX_STEP_SECONDS = 60.0
MAX_TOTAL_SECONDS = 120.0
AIMS = "an entity's name, a place in the view such as [0.2, -0.1], or null to let go"
EXAMPLE = '[{"set": {"throttle": 1}, "seconds": 3}, {"set": {"steer": 1}, "seconds": 2}]'

_ACTION = re.compile(r"[a-z][a-z0-9_]{0,39}\Z")


class StepError(ValueError):
    """Steps that cannot be played; the message says how to write them."""


def _wrong(what: str) -> StepError:
    return StepError(f"{what}. Write steps like {EXAMPLE}")


def normalise(steps: Any, extra_actions: Iterable[str] = (),
              entities: Iterable[str] = ()) -> Tuple[List[Dict[str, Any]], List[str]]:
    """``(steps, warnings)``; each step ``{"set": {action: number | None}, "seconds": s}``,
    and ``"aim"`` (an entity's name, ``[x, y]`` or None) only where it was asked for.

    ``entities``: the names in the game, to tell a wrong one to aim at; none
    skips that check. No steps at all still loads the game and lets it run for
    a second.
    """
    if isinstance(steps, str):
        try:
            steps = json.loads(steps)
        except ValueError:
            raise _wrong("steps is not a list") from None
    if steps is None:
        steps = []
    if isinstance(steps, dict):
        steps = [steps]
    if not isinstance(steps, (list, tuple)):
        raise _wrong("steps is not a list")
    if len(steps) > MAX_STEPS:
        raise _wrong(f"At most {MAX_STEPS} steps, not {len(steps)}")
    known = {*STANDARD_ACTIONS, *extra_actions}
    warnings: List[str] = []
    out = [_step(step, index, known, warnings) for index, step in enumerate(steps, 1)]
    _check_names(out, sorted(entities), warnings)
    total = sum(step["seconds"] for step in out)
    if total > MAX_TOTAL_SECONDS:
        raise _wrong(f"At most {MAX_TOTAL_SECONDS:g} seconds in all, not {total:g}")
    return out or [{"set": {}, "seconds": 1.0}], list(dict.fromkeys(warnings))


def _step(step: Any, index: int, known: set, warnings: List[str]) -> Dict[str, Any]:
    if not isinstance(step, dict):
        raise _wrong(f"Step {index} is not an object")
    extra = sorted(str(key) for key in step if key not in ("set", "aim", "seconds"))
    if extra:
        raise _wrong(f"Step {index} has {', '.join(extra)[:80]}; a step has only \"set\", \"aim\" and \"seconds\"")
    seconds = step.get("seconds", 1.0)
    if not _number(seconds) or not 0 < seconds <= MAX_STEP_SECONDS:
        raise _wrong(f"Step {index}: \"seconds\" must be above 0 and at most {MAX_STEP_SECONDS:g}")
    values = step.get("set")
    if values is None:
        values = {}
    if not isinstance(values, dict):
        raise _wrong(f"Step {index}: \"set\" must be an object")
    pressed: Dict[str, Any] = {}
    for name, value in values.items():
        if not isinstance(name, str) or not _ACTION.match(name):
            raise _wrong(f"Step {index}: {str(name)[:40]!r} is not an action name")
        if value is not None and not isinstance(value, bool) and not _number(value):
            raise _wrong(f"Step {index}: \"{name}\" needs a number, true, false or null")
        if name not in known:
            close = difflib.get_close_matches(name, sorted(known), 1)
            warnings.append(f"The game has no action \"{name}\"" + (f"; did you mean \"{close[0]}\"?" if close else ""))
        if value is not None:
            value = float(value)
            if abs(value) > 1:
                warnings.append(f"\"{name}\" goes from -1 to 1; {value:g} was cut to {math.copysign(1, value):g}")
                value = math.copysign(1.0, value)
        pressed[name] = value
    clean = {"set": pressed, "seconds": float(seconds)}
    if "aim" in step:
        clean["aim"] = _aim(step["aim"], index, warnings)
    return clean


def _aim(value: Any, index: int, warnings: List[str]) -> Any:
    if value is None or (isinstance(value, str) and value.strip()):
        return value
    if not isinstance(value, (list, tuple)) or len(value) != 2 or not all(map(_number, value)):
        raise _wrong(f"Step {index}: \"aim\" is {AIMS}")
    place = [max(-1.0, min(1.0, float(part))) for part in value]
    if place != [float(part) for part in value]:
        warnings.append(f"The view goes from -1 to 1 each way; the aim at [{value[0]:g}, {value[1]:g}] was cut to "
                        f"[{place[0]:g}, {place[1]:g}]")
    return place


def _check_names(steps: List[Dict[str, Any]], entities: List[str], warnings: List[str]) -> None:
    for name in {step["aim"]: None for step in steps if isinstance(step.get("aim"), str)}:
        if entities and name not in entities:
            close = difflib.get_close_matches(name, entities, 1)
            warnings.append(f"Nothing in the game is called \"{name}\" to aim at, unless a script makes it"
                            + (f"; did you mean \"{close[0]}\"?" if close else ""))


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
