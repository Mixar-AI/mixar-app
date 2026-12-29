# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Collect the plugins of every installed Blender version.

People keep several Blender versions and rarely move every add-on along, so
one version is never the whole answer: a single extension under 5.3 must not
hide a full set of add-ons under 3.6. All versions are read and merged into
one list.

- One row per plugin name. Blender offers to copy the previous version's
  add-ons on upgrade, so the same plugin often sits under several versions;
  the copy from the newest one is kept. Names compare case-insensitively,
  because that is how the destination folder behaves on Windows and macOS.
- A plugin that is an extension in a newer version and a legacy add-on in an
  older one is still one plugin: enabling both would register it twice.
- "No Blender at all" (``None``) and "Blender installed, nothing to import"
  (``has_plugins == False``) are different answers.

No ``bpy`` import — unit-testable outside Blender.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path

from . import discovery
from .enumerate import PluginInfo, list_user_plugins


@dataclass(frozen=True)
class SourceScan:
    """What every installed Blender version has to offer."""

    versions: list[str]    # every version found, newest first
    path: Path             # the folder holding the newest version's folder
    plugins: list[PluginInfo] = field(default_factory=list)

    @property
    def has_plugins(self) -> bool:
        return bool(self.plugins)

    @property
    def plugin_versions(self) -> list[str]:
        """The versions ``plugins`` come from, newest first."""
        return list(dict.fromkeys(info.source_version for info in self.plugins))


def scan_sources(bases: list[Path] | None = None, **kwargs) -> SourceScan | None:
    """Merge the user plugins of every installed Blender version.

    Returns ``None`` only when no Blender config dir exists at all.
    ``bases`` / ``**kwargs`` are forwarded to
    :func:`discovery.find_source_versions` so tests can pin the
    platform/home/env.
    """
    found = discovery.find_source_versions(bases=bases, **kwargs)
    if not found:
        return None

    merged: dict[str, PluginInfo] = {}
    for version, version_dir in found:    # newest first, so the first copy wins
        for info in list_user_plugins(version_dir):
            merged.setdefault(info.name.casefold(), replace(info, source_version=version))

    return SourceScan(
        versions=[version for version, _path in found],
        path=found[0][1].parent,
        plugins=list(merged.values()),
    )


def has_importable_plugins(bases: list[Path] | None = None, **kwargs) -> bool:
    """True when at least one installed Blender has user plugins to import."""
    scan = scan_sources(bases=bases, **kwargs)
    return scan is not None and scan.has_plugins
