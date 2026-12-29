# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The agent's whole surface for the built-in game engine.

Backend tools, MCP clients and raw agent scripts all call these functions and
nothing else in the module. Every one returns a JSON-safe dict with ``ok``,
never raises, and neither takes nor returns a local path. The functions live
in the ``api_*`` modules by area; this file only gathers them.
"""

from .api_authoring import *  # noqa: F401,F403
from .api_authoring import __all__ as _authoring
from .api_build import *  # noqa: F401,F403
from .api_build import __all__ as _build
from .api_preview import *  # noqa: F401,F403
from .api_preview import __all__ as _preview
from .api_publish import *  # noqa: F401,F403
from .api_publish import __all__ as _publish

__all__ = [*_authoring, *_build, *_preview, *_publish]
