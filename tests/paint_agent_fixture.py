# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Load the real agent helpers and their siblings without registering paint UI."""

from importlib import import_module
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock, patch


def load_paint_common(bpy):
    tools = ModuleType("_paint_tools_fixture")
    root = Path(__file__).resolve().parents[1]
    tools.__path__ = [str(root / "src/scripts/mixar/modules/paint/core/agent_tools")]
    # Keep local imports, including the selection module and its bpy binding,
    # within this fixture so the next test gets its own context.
    with patch.dict(sys.modules, {
        tools.__name__: tools,
        "bpy": bpy,
        "mixar.config.logging_config": SimpleNamespace(get_logger=lambda name: MagicMock()),
        "mixar.modules.paint.utils.constants": SimpleNamespace(MP_GROUP_PREFIX="MP_"),
    }):
        return import_module(f"{tools.__name__}._common")
