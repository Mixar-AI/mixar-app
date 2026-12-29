# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Scene-state half of ``ScriptExecutor``: the before/after snapshot that
reports created / modified / deleted objects, and the Object-mode restore
that undoes an interaction-mode change a script left behind.
"""

from mixar.config.logging_config import get_logger

from types import BuiltinFunctionType

import bpy

from .animation_effects import animation_fingerprint, snapshot_properties_changed

logger = get_logger(__name__)


def _native_state(snapshot):
    token, owners = snapshot("agent")
    animations, cache = {}, {}
    for obj in owners:
        try:
            animations[obj.name] = animation_fingerprint(obj, cache)
        except Exception as exc:
            logger.warning("Animation snapshot unavailable for %s: %s", obj.name, exc)
            animations[obj.name] = None
    return {"token": token, "animations": animations, "snapshot": snapshot}


def _changed_rows(state, other):
    from .animation_effects import empty_fingerprint

    rows = state["snapshot"]("diff", 0, state["token"], other["token"])
    # Details on just one side still require the exact empty digest on the other
    # (e.g. removing the last constraint or assigning an action to a static mesh).
    empty = empty_fingerprint()
    return {"objects": {
        name: {"base": row[1:6], "animation": state["animations"].get(name, empty)}
        for name, row in rows.items()
    }}


class SceneStateMixin:
    """Mixed into ``ScriptExecutor``; reads ``self._current_session``."""

    _current_session: str = ""
    # Per chat session: the interaction mode the FIRST script of the turn
    # found (see `note_turn_mode`). Cleared by `restore_turn_mode`.
    _turn_start_modes: dict

    @staticmethod
    def _interaction_mode() -> str:
        try:
            return str(bpy.context.mode or "")
        except Exception:  # noqa: BLE001
            return ""

    def note_turn_mode(self, session_id: str, mode_before: str) -> None:
        """Remember the mode a turn started in, once per session.

        A script may leave the tab in Edit / Sculpt / Texture Paint mode on
        purpose — a later script of the same turn expects to find it there —
        so nothing is restored between scripts. The mode is put back at the
        END of the turn (`restore_turn_mode`), and only when the turn began in
        Object mode: a user who was sculpting keeps their mode.
        """
        modes = self.__dict__.setdefault("_turn_start_modes", {})
        modes.setdefault(session_id or "", mode_before)

    def restore_turn_mode(self, session_id: str) -> bool:
        """Return the session's tab to Object mode at the end of its turn.

        Called with the window pinned to that tab (the routing pin). Returns
        True when a mode_set ran.
        """
        modes = self.__dict__.setdefault("_turn_start_modes", {})
        mode_before = modes.pop(session_id or "", None)
        if mode_before != "OBJECT":
            return False
        mode_after = self._interaction_mode()
        if not mode_after or mode_after == "OBJECT":
            return False
        try:
            bpy.ops.object.mode_set(mode="OBJECT")
        except Exception as exc:  # noqa: BLE001
            logger.debug("Object mode restore skipped: %s", exc)
            return False
        try:
            from mixar.modules.common.scenes_log import slog
            slog("mode.restored", None, session_id=session_id, left_in=mode_after)
        except Exception:  # noqa: BLE001
            pass
        return True

    def _capture_scene_state(self) -> dict:
        """Capture current scene state for change detection."""
        snapshot = getattr(getattr(getattr(bpy, "app", None), "timers", None), "_mixar_snapshot", None)
        if isinstance(snapshot, BuiltinFunctionType):
            return _native_state(snapshot)
        state = {
            "objects": {},
            "materials": set(),
        }

        try:
            action_cache = {}
            for obj in bpy.data.objects:
                try:
                    animation = animation_fingerprint(obj, action_cache)
                except Exception as exc:
                    logger.warning("Animation snapshot unavailable for %s: %s", obj.name, exc)
                    animation = None
                state["objects"][obj.name] = {
                    "type": obj.type,
                    "location": tuple(obj.location),
                    "rotation": tuple(obj.rotation_euler),
                    "scale": tuple(obj.scale),
                    "material_count": (
                        len(obj.material_slots) if hasattr(obj, "material_slots") else 0
                    ),
                    "animation": animation,
                }
            state["materials"] = set(mat.name for mat in bpy.data.materials)

        except (AttributeError, RuntimeError) as e:
            logger.debug(f"Warning: Could not capture scene state: {e}")

        return state

    def _detect_changes(self, before: dict, after: dict) -> dict:
        """Detect what changed between two scene states."""
        if "token" in before:
            before, after = _changed_rows(before, after), _changed_rows(after, before)
        before_objects = set(before.get("objects", {}).keys())
        after_objects = set(after.get("objects", {}).keys())

        created = list(after_objects - before_objects)
        deleted = list(before_objects - after_objects)

        modified = []
        for obj_name in before_objects & after_objects:
            before_props = before["objects"].get(obj_name, {})
            after_props = after["objects"].get(obj_name, {})
            if snapshot_properties_changed(before_props, after_props):
                modified.append(obj_name)

        return {
            "created": created,
            "modified": modified,
            "deleted": deleted,
        }


def _external_handlers():
    # An operator fallback during checkpointing can flush the graph before
    # the first assignment. Arbitrary callbacks may edit unrelated objects.
    handlers = getattr(getattr(bpy, "app", None), "handlers", None)
    for event in ("depsgraph_update_pre", "depsgraph_update_post",
                  "frame_change_pre", "frame_change_post"):
        for callback in getattr(handlers, event, ()):
            if not (getattr(callback, "__module__", "") or "").startswith("mixar."):
                return True
    return False


def _transforms(names, *, check=False):
    objects = {}
    for name in names:
        obj = bpy.data.objects[name]
        if check and (getattr(obj, "is_evaluated", False) or getattr(obj, "library", None)
                      or getattr(obj, "override_library", None) or getattr(obj, "constraints", ())
                      or getattr(obj, "animation_data", None) or getattr(obj, "mode", "OBJECT") != "OBJECT"):
            return None
        # Children inherit world matrices. Only local transforms are part of
        # the report. Object.children itself would search the whole file.
        objects[name] = {"location": tuple(obj.location), "rotation": tuple(obj.rotation_euler),
                         "scale": tuple(obj.scale)}
    return {"targets": names, "objects": objects}


def script_snapshot(executor, tree, raw):
    if raw:
        from .sandbox_validator import transform_targets
        names = transform_targets(tree)
        # A linked same-name ID can shadow the target in the global diff.
        try:
            if names and not bpy.data.libraries and not _external_handlers():
                values = _transforms(names, check=True)
                if values is not None:
                    return values
        except (KeyError, AttributeError, ReferenceError, TypeError, UnicodeError, RuntimeError):
            pass
    return executor._capture_scene_state()


def script_changes(executor, before):
    after = _transforms(before["targets"]) if "targets" in before else executor._capture_scene_state()
    return executor._detect_changes(before, after)
