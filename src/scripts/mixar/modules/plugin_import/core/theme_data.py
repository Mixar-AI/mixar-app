# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""A Blender theme as plain data, and back.

Shared by the preferences worker (reads the old theme) and the app (applies
it), so it imports neither ``bpy`` nor anything from Mixar: both sides pass in
the ``Theme`` they hold.

Mixar's own colours are never part of the data: a Blender theme says nothing
about them, and importing one must not blank the island or the Moodboard.
"""

from __future__ import annotations

# Theme members that belong to Mixar, or that are not colours at all.
MIXAR_SPACES = frozenset({"mixie_chat", "mixie", "agent_bubble"})
MIXAR_PREFIX = "mixar_"
_SKIP = MIXAR_SPACES | {"rna_type", "name", "filepath", "theme_area"}
# RNA name -> the name old files store it under, where the two differ.
_STORED_AS = {
    "show_shaded": "shaded",
    "background_type": "show_back_grad",
    "group_socket_node": "console_output",
}
_VALUES = frozenset({"FLOAT", "INT", "BOOLEAN", "ENUM"})


def _properties(struct):
    for prop in struct.bl_rna.properties:
        name = prop.identifier
        if name not in _SKIP and not name.startswith(MIXAR_PREFIX):
            yield name, prop


def _is_theme_struct(prop) -> bool:
    """Only follow pointers that stay inside the theme."""
    return prop.fixed_type is not None and prop.fixed_type.identifier.startswith("Theme")


def theme_to_data(theme) -> dict:
    """Every colour and number of ``theme`` as nested dicts."""
    out = {}
    for name, prop in _properties(theme):
        if prop.type == "POINTER":
            if _is_theme_struct(prop) and getattr(theme, name) is not None:
                out[name] = theme_to_data(getattr(theme, name))
        elif prop.type == "COLLECTION":
            if _is_theme_struct(prop):
                out[name] = [theme_to_data(item) for item in getattr(theme, name)]
        elif prop.type in _VALUES and not prop.is_readonly:
            value = getattr(theme, name)
            if getattr(prop, "is_array", False):
                value = list(value)
            elif isinstance(value, set):
                continue
            out[name] = value
    return out


def _is_zero(value) -> bool:
    if isinstance(value, dict):
        return all(_is_zero(item) for item in value.values())
    if isinstance(value, list):
        return all(_is_zero(item) for item in value)
    return not isinstance(value, str) and not value


def drop_missing(data: dict, old_names: frozenset[str]) -> dict:
    """``data`` without the fields the old theme did not have.

    A missing field reads as zero. So does a real black, which is kept when
    the old theme had a field of that name; a group that is zero throughout
    was missing as a whole.
    """
    out = {}
    for name, value in data.items():
        if isinstance(value, dict):
            if not _is_zero(value):
                out[name] = drop_missing(value, old_names)
        elif isinstance(value, list) and value and isinstance(value[0], dict):
            if not _is_zero(value):
                out[name] = [drop_missing(item, old_names) for item in value]
        elif _STORED_AS.get(name, name) in old_names or not (_is_zero(value) or isinstance(value, str)):
            out[name] = value
    return out


def apply_theme(theme, data: dict) -> int:
    """Write ``data`` into ``theme``; returns how many values were set.

    Unknown names are ignored, so data from any version is safe to apply.
    """
    known = dict(_properties(theme))
    count = 0
    for name, value in data.items():
        prop = known.get(name)
        if prop is None:
            continue
        if isinstance(value, dict):
            if prop.type == "POINTER" and _is_theme_struct(prop):
                count += apply_theme(getattr(theme, name), value)
        elif prop.type == "COLLECTION":
            if _is_theme_struct(prop):
                for item, item_data in zip(getattr(theme, name), value):
                    count += apply_theme(item, item_data)
        elif prop.type in _VALUES and not prop.is_readonly:
            try:
                setattr(theme, name, value)
                count += 1
            except (TypeError, ValueError):
                continue    # another type or length in this version
    return count
