# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read what Blender itself will not carry over from an old ``userpref.blend``.

Blender 5.0 reorganised themes, and its loader resets every theme saved by an
earlier version to the default. Most of the old colours still exist under the
same name, so the worker loads a COPY whose stored version says 5.0: the reset
is skipped and Blender's name-based struct conversion fills in what matches.
Fields the old file never had come back as zero; :func:`theme_field_names`
tells those apart from colours that really are black.

Pure module — no ``bpy`` import.
"""

from __future__ import annotations

import re
import struct

# The first preferences version whose theme Blender 5.3 loads without a reset
# (``versioning_userdef.cc``: "compatibility breaking changes in 5.0").
THEME_COMPATIBLE = (500, 111)

# Structs a theme is made of, across Blender 3.x and 4.x.
_THEME_STRUCTS = frozenset({
    "bTheme", "ThemeUI", "ThemeSpace", "ThemeWireColor", "ThemeCollectionColor",
    "ThemeStripColor", "uiWidgetColors", "uiWidgetStateColors", "uiPanelColors",
})
_HEADER = re.compile(rb"^BLENDER([-_])v(\d)(\d\d)")
_MEMBER = re.compile(r"[A-Za-z_]\w*")


class OldPreferences:
    """A Blender 3.x / 4.x ``userpref.blend`` held in memory."""

    def __init__(self, data: bytes):
        match = _HEADER.match(data)
        if match is None or match.group(1) != b"-":
            raise ValueError("not a 64-bit Blender 3.x or 4.x preferences file")
        self._data = data
        self._blocks = dict(self._read_blocks())
        if not {b"GLOB", b"USER", b"DNA1"} <= set(self._blocks):
            raise ValueError("no preferences in the file")

    def _read_blocks(self):
        """(code, (start, length)) of every block."""
        pos, data = 12, self._data
        while pos + 24 <= len(data):
            code, length = struct.unpack_from("<4si", data, pos)
            if code == b"ENDB" or length < 0:
                return
            yield code, (pos + 24, length)
            pos += 24 + length

    def as_compatible(self) -> bytes:
        """The file claiming to come from Blender 5.0.

        Preferences versioning goes by the header's version and the
        sub-version in ``FileGlobal`` (a ``short`` after its 4-byte name).
        """
        version, subversion = THEME_COMPATIBLE
        start, _length = self._blocks[b"GLOB"]
        at = start + 4
        return (b"BLENDER-v" + str(version).encode() + self._data[12:at]
                + struct.pack("<h", subversion) + self._data[at + 2:])

    def theme_field_names(self) -> frozenset[str]:
        """Every member name the old theme structs had."""
        start, length = self._blocks[b"DNA1"]
        dna = self._data[start:start + length]
        pos = 4    # "SDNA"

        def section(tag: bytes) -> int:
            nonlocal pos
            pos = (pos + 3) & ~3
            if dna[pos:pos + 4] != tag:
                raise ValueError("unreadable struct description")
            pos += 4
            if tag == b"TLEN":
                return 0
            (count,) = struct.unpack_from("<i", dna, pos)
            pos += 4
            return count

        def strings(count: int) -> list[str]:
            nonlocal pos
            out = []
            for _ in range(count):
                end = dna.index(b"\0", pos)
                out.append(dna[pos:end].decode("utf-8", "replace"))
                pos = end + 1
            return out

        names = strings(section(b"NAME"))
        types = strings(section(b"TYPE"))
        section(b"TLEN")
        pos += 2 * len(types)
        found = set()
        for _ in range(section(b"STRC")):
            type_index, members = struct.unpack_from("<hh", dna, pos)
            pos += 4
            if types[type_index] in _THEME_STRUCTS:
                for i in range(members):
                    (name_index,) = struct.unpack_from("<h", dna, pos + 4 * i + 2)
                    found.add(_MEMBER.search(names[name_index]).group())
            pos += 4 * members
        return frozenset(found)


def parse_old_preferences(data: bytes) -> OldPreferences | None:
    """The file parsed, or ``None`` when Blender can load its theme itself."""
    match = _HEADER.match(data)
    if match is None or int(match.group(2)) >= 5:
        return None
    return OldPreferences(data)
