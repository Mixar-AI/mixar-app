# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The user's shortcut changes as plain data, and back.

Only what the user CHANGED is carried, one ``{"old", "new"}`` pair per
shortcut, never whole keymaps: Mixar's own shortcuts live in the same keymaps,
and replacing one would double or drop them. ``old`` is ``None`` for a
shortcut the user added, ``new`` is ``None`` for one the user deleted.

Shared by the preferences worker (reads) and the app (applies), so it imports
neither ``bpy`` nor anything from Mixar. Both sides run the same Mixar build,
so a default shortcut reads the same in both.
"""

from __future__ import annotations

_MODIFIERS = ("shift", "ctrl", "alt", "oskey", "hyper")
# On every props struct, but not a setting (a keyconfig's options carry both).
_NOT_SETTINGS = frozenset({"rna_type", "bl_idname"})
_PLAIN = ("type", "value", "any", *_MODIFIERS, "key_modifier", "direction", "repeat", "active")


# ---------------------------------------------------------------------------
# Operator / keyconfig properties
# ---------------------------------------------------------------------------


def props_to_data(props) -> dict:
    """The properties that are set on ``props`` (JSON-safe)."""
    out = {}
    if props is None:
        return out
    for prop in props.bl_rna.properties:
        name = prop.identifier
        if name in _NOT_SETTINGS or not props.is_property_set(name):
            continue
        value = getattr(props, name)
        if prop.type == "POINTER":
            if value is not None:
                out[name] = {"props": props_to_data(value)}
        elif prop.type == "COLLECTION":
            continue
        elif isinstance(value, set):
            out[name] = {"set": sorted(value)}
        elif getattr(prop, "is_array", False):
            out[name] = [list(v) if hasattr(v, "__len__") else v for v in value]
        else:
            out[name] = value
    return out


def set_props(props, data: dict) -> None:
    """Make the set properties of ``props`` match ``data``."""
    if props is None:
        return
    known = set(props.bl_rna.properties.keys()) - _NOT_SETTINGS
    for name in known - set(data):
        if props.is_property_set(name):
            props.property_unset(name)
    for name, value in data.items():
        if name in known:
            set_option(props, name, value)


def set_option(props, name: str, value) -> None:
    """Set one property from its :func:`props_to_data` form."""
    try:
        if isinstance(value, dict) and "props" in value:
            set_props(getattr(props, name), value["props"])
        else:
            setattr(props, name, set(value["set"]) if isinstance(value, dict) else value)
    except (AttributeError, TypeError, ValueError):
        pass    # it changed since that Blender; keep the default


# ---------------------------------------------------------------------------
# Shortcuts
# ---------------------------------------------------------------------------


def item_to_data(item, modal: bool) -> dict:
    data = {name: getattr(item, name) for name in _PLAIN if hasattr(item, name)}
    data["id"] = item.propvalue if modal else item.idname
    if not modal:
        data["props"] = props_to_data(item.properties)
    return data


def _set_item(item, data: dict, modal: bool) -> None:
    if modal:
        item.propvalue = data["id"]
    elif item.idname != data["id"]:
        item.idname = data["id"]
    item.map_type = data["map_type"]
    for name in ("type", "value", "key_modifier", "direction", "repeat", "active"):
        if name in data:
            setattr(item, name, data[name])
    item.any = data["any"]
    if not data["any"]:
        for name in _MODIFIERS:
            if name in data and hasattr(item, name):
                setattr(item, name, data[name])
    if not modal:
        set_props(item.properties, data["props"])


def _add_item(keymap, data: dict) -> None:
    items = keymap.keymap_items
    new = items.new_modal if keymap.is_modal else items.new
    item = new(data["id"], data["type"], data["value"])
    _set_item(item, data, keymap.is_modal)


def _with_map_type(item, modal: bool) -> dict:
    return {**item_to_data(item, modal), "map_type": item.map_type}


def _find(keymaps, keymap):
    return next((km for km in keymaps if km.name == keymap["name"]
                 and km.space_type == keymap["space"] and km.region_type == keymap["region"]), None)


def _identity(keymap) -> dict:
    return {"name": keymap.name, "space": keymap.space_type, "region": keymap.region_type}


def changes_to_data(keyconfigs) -> list[dict]:
    """Every shortcut the user changed, grouped by keymap."""
    out = []
    for keymap in keyconfigs.user.keymaps:
        if not keymap.is_user_modified:
            continue
        identity = _identity(keymap)
        base = (_find(keyconfigs.active.keymaps, identity)
                or _find(keyconfigs.default.keymaps, identity))
        modal = keymap.is_modal
        defaults = {item.id: item for item in base.keymap_items} if base else {}
        changes, seen = [], set()
        for item in keymap.keymap_items:
            seen.add(item.id)
            if not (item.is_user_modified or item.is_user_defined):
                continue
            old = None if item.is_user_defined else defaults.get(item.id)
            changes.append({"old": _with_map_type(old, modal) if old else None,
                            "new": _with_map_type(item, modal)})
        changes.extend({"old": _with_map_type(item, modal), "new": None}
                       for item_id, item in defaults.items() if item_id not in seen)
        if changes:
            out.append({**identity, "changes": changes})
    return out


def apply_changes(keyconfigs, keymaps: list[dict]) -> dict[str, int]:
    """Repeat ``keymaps`` on this app's user keyconfig.

    A change whose default shortcut is not here (Mixar replaced it, or an
    earlier import already moved it) is left out rather than guessed at.
    """
    counts = {"applied": 0, "already": 0, "skipped": 0}
    for data in keymaps:
        keymap = _find(keyconfigs.user.keymaps, data)
        if keymap is None:
            counts["skipped"] += len(data["changes"])
            continue
        modal = keymap.is_modal
        for change in data["changes"]:
            old, new = change["old"], change["new"]
            here = [(item, _with_map_type(item, modal)) for item in keymap.keymap_items]
            if new is not None and any(found == new for _item, found in here):
                counts["already"] += 1
                continue
            target = next((item for item, found in here if found == old), None)
            if old is not None and target is None:
                counts["already" if new is None else "skipped"] += 1
                continue
            try:
                if new is None:
                    keymap.keymap_items.remove(target)
                elif target is None:
                    _add_item(keymap, new)
                else:
                    _set_item(target, new, modal)
                counts["applied"] += 1
            except (RuntimeError, TypeError, ValueError):
                counts["skipped"] += 1
    return counts
