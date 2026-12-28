# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""What every agent-facing function shares.

``@agent_function`` makes a function safe to hand to a model: it always
returns a JSON-safe dict with ``ok``, never raises, never lets a local path
out in an error, and accepts the backend tool's whole params dict as its one
argument (``setup_vehicle(__PARAMS__)``): keys the function does not take are
ignored, or collected when it takes ``**props``.
"""

from __future__ import annotations

import functools
import inspect
import json

from mixar.config.logging_config import get_logger

from .document import json_safe

_logger = get_logger(__name__)
# Keys a tool adds for itself; never a marker prop or a character option.
_TOOL_KEYS = ("action", "operation", "scene", "scene_id", "scene_name", "session_id", "tool",
              "tool_name", "request_id")


class GameError(Exception):
    """A refusal the agent can act on. The text is shown as it is."""


def scrub(exc: BaseException) -> str:
    """Exception text without local paths."""
    try:
        from mixar.modules.space_mixie_chat.core.agent_export import scrub_error

        return scrub_error(exc)
    except Exception:  # noqa: BLE001 - the class name is always safe
        return exc.__class__.__name__


def failure(error: str, **extra) -> dict:
    return {"ok": False, "error": error, **extra}


def _jsonish(value):
    """A model sometimes sends a list or an object as JSON text."""
    if isinstance(value, str) and value.strip()[:1] in ("{", "["):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _unpack(function, args, kwargs):
    """``(args, kwargs)`` with a whole params dict spread over the parameters."""
    if len(args) != 1 or kwargs or not isinstance(args[0], dict):
        return args, kwargs
    params = args[0]
    signature = inspect.signature(function).parameters
    names = [n for n, p in signature.items() if p.kind != inspect.Parameter.VAR_KEYWORD]
    extra = next((n for n, p in signature.items() if p.kind == inspect.Parameter.VAR_KEYWORD), None)
    if not any(name in params for name in names):
        # Nothing in it is ours. A function whose first argument IS an object
        # (``configure_game({"title": "..."})``) was simply called with it.
        takes_object = getattr(function, "takes_object", False)
        return (args, kwargs) if takes_object else ((), {})
    # An explicit null means "not given" for a parameter that has a default.
    unpacked = {name: params[name] for name in names if name in params
                and not (params[name] is None
                         and signature[name].default is not inspect.Parameter.empty)}
    if extra:
        for nested in ("props", "options"):
            if isinstance(params.get(nested), dict):
                unpacked.update({str(k): v for k, v in params[nested].items() if k not in names})
        unpacked.update({k: v for k, v in params.items()
                         if k not in names and k not in _TOOL_KEYS and k not in ("props", "options")})
    return (), unpacked


def agent_function(function=None, *, takes_object: bool = False, text: tuple = ()):
    """Decorate an agent API function (see the module docstring).

    ``takes_object``: the first argument is itself an object. ``text``: string
    parameters that must stay as sent, even when they look like JSON."""
    if function is None:
        return functools.partial(agent_function, takes_object=takes_object, text=text)
    function.takes_object = takes_object

    @functools.wraps(function)
    def call(*args, **kwargs):
        try:
            args, kwargs = _unpack(function, args, kwargs)
            kwargs = {k: (v if k in text else _jsonish(v)) for k, v in kwargs.items()}
            result = function(*args, **kwargs)
            result = result if isinstance(result, dict) else {"result": result}
            return json_safe({"ok": True, **result})
        except GameError as exc:
            return failure(str(exc))
        except TypeError as exc:
            if "argument" in str(exc) and function.__name__ in str(exc):
                return failure(scrub(exc))  # a missing or unexpected argument: say which
            _logger.warning("game_engine %s failed: %s", function.__name__, exc)
            return failure(f"{function.__name__} failed ({type(exc).__name__}): {scrub(exc)}")
        except Exception as exc:  # noqa: BLE001 - the agent always gets a dict
            _logger.warning("game_engine %s failed: %s", function.__name__, exc)
            return failure(f"{function.__name__} failed ({type(exc).__name__}): {scrub(exc)}")

    return call


def flag(value, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def text_value(value, default: str = "") -> str:
    return default if value is None else str(value)


def number(value, label: str, default=None):
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        raise GameError(f"{label} must be a number") from None


def vector(value, label: str, default=None) -> list | None:
    """Three numbers, as ``[x, y, z]`` or ``{"x":, "y":, "z":}``."""
    if value is None:
        return default
    if isinstance(value, dict):
        value = [value.get(axis, 0.0) for axis in "xyz"]
    try:
        result = [float(v) for v in value]
    except (TypeError, ValueError):
        raise GameError(f"{label} must be [x, y, z]") from None
    if len(result) != 3 or not all(abs(v) < 1e7 for v in result):  # rejects NaN too
        raise GameError(f"{label} must be three finite numbers, [x, y, z]")
    return result


def names_list(value, label: str) -> list | None:
    if value is None:
        return None
    if isinstance(value, str):
        return [value]
    if not isinstance(value, (list, tuple)):
        raise GameError(f"{label} must be a list of object names")
    return [str(v) for v in value]
