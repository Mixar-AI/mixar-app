# SPDX-FileCopyrightText: 2024 Mixar Authors
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Collect UI sources and synthetic packages from the same directory entries."""

import os
from pathlib import Path
import sys
from types import ModuleType

# The profile card in topbar.py draws Python operators. Drawing it before
# those operators are registered can crash Windows during startup.
DISPLAY_KEYWORDS = ('panel', 'header', 'toolbar', 'topbar', 'menu')


def _priority(path):
    # Keymaps need operator properties. Panels and menus draw those operators.
    parts = {p.lower() for p in path.parts}
    stem = path.stem.lower()
    if 'properties' in parts:
        priority = 0
    elif any(kw in stem for kw in DISPLAY_KEYWORDS) or parts & {'panels', 'menus'}:
        priority = 3
    elif 'keymap' in stem:
        priority = 2
    else:
        priority = 1
    return priority, len(path.parts), str(path)


def _package(name, directory):
    if name not in sys.modules:
        package = ModuleType(name)
        package.__path__ = [str(directory)]
        sys.modules[name] = package


def discover(modules_path, package=None, max_depth=5):
    """Scan once, optionally registering namespace parents up to max_depth.

    scandir already gives Windows the file types and names. Use them for
    __init__ and sibling checks too, avoiding per-directory file opens.
    UI discovery continues below the synthetic package depth limit.
    """
    ui_files = []

    def visit(directory, name, depth, in_ui, shadowed=False):
        try:
            with os.scandir(directory) as entries:
                children = []
                sources = set()
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        if not entry.name.startswith(('__', '.')):
                            children.append(entry)
                    else:
                        if name and depth > 0:
                            sources.add(os.path.normcase(entry.name))
                        if in_ui and entry.name.endswith('.py') and not entry.name.startswith('__'):
                            ui_files.append(Path(entry.path))
        except OSError:
            return

        if name and depth > 0 and not shadowed and '__init__.py' not in sources:
            _package(name, directory)
        children.sort(key=lambda child: (child.name != 'properties', child.name))
        for child in children:
            child_name = f'{name}.{child.name}' if name and depth > 1 else None
            visit(child.path, child_name, depth - 1, in_ui or child.name == 'ui',
                  os.path.normcase(child.name + '.py') in sources)

    root = Path(modules_path)
    visit(root, package, max_depth, False, bool(package and root.with_suffix('.py').exists()))
    ui_files.sort(key=_priority)
    return ui_files


def setup(mixar_path):
    for name in ('mixar', 'mixar.bootstrap', 'mixar.config'):
        path = mixar_path if name == 'mixar' else mixar_path / name.split('.')[1]
        if name not in sys.modules and not (path / '__init__.py').exists() and not path.with_suffix('.py').exists():
            _package(name, path)
    # modules itself plus five levels inside each module.
    return discover(mixar_path / 'modules', 'mixar.modules', max_depth=6)
