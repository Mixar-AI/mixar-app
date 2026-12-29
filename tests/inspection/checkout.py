# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Run this checkout's inspection modules with the binary's RNA and bootstrap."""
from pathlib import Path
import sys
from types import ModuleType


def load():
    scripts = Path(__file__).resolve().parents[2] / 'src/scripts'
    sys.path.insert(0, str(scripts))
    package = 'mixar.modules.space_mixie_chat.core'
    core = sys.modules.get(package)
    if core is None:
        core = sys.modules[package] = ModuleType(package)
        core.__path__ = []
    # Preserve bootstrap services and their shutdown callbacks. In particular,
    # atexit must not import an operator class for the first time after RNA exits.
    if 'mixar.bootstrap.shutdown_hooks' in sys.modules:
        from mixar.modules.space_mixie_chat.ui.operators import chat_ops  # noqa: F401
    root = scripts / 'mixar/modules/space_mixie_chat/core'
    core.__path__ = [str(root), *core.__path__]
    for name in ('inspection_bounds', 'inspection_capture', 'inspection_preview', 'inspection_job',
                 'preview_render', 'preview_settings', 'render_scene'):
        sys.modules.pop(f'{package}.{name}', None)
        vars(core).pop(name, None)
    from mixar.modules.space_mixie_chat.core import preview_render
    assert Path(preview_render.__file__).resolve().parent == root
    return preview_render
