# SPDX-FileCopyrightText: 2024 Mixar Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Root-level pytest conftest: pre-stub bpy and related Blender modules so
that tests can be run outside of Blender without import errors."""
import sys
from unittest.mock import MagicMock


def _install_bpy_stubs():
    """Install minimal bpy stub hierarchy into sys.modules."""
    # Register top-level and all known sub-modules that Mixar code imports.
    stub_names = [
        'bpy', 'bpy.types', 'bpy.props', 'bpy.utils', 'bpy.app',
        'bpy.app.handlers', 'bpy.app.timers', 'bpy.context', 'bpy.data',
        'bpy.ops', 'bpy.ops.mixar',
        # The rest of what Blender puts on sys.path. Without these, a module
        # is untestable purely because it imports one of them at module
        # scope, which pushes its logic into source-level assertions that
        # cannot actually run it. Stubbing them costs nothing: nothing here
        # can import the real ones anyway.
        'bpy_extras', 'bpy_extras.view3d_utils', 'bpy_extras.object_utils',
        'mathutils', 'mathutils.geometry',
        'gpu', 'gpu.state', 'gpu.shader', 'gpu.texture',
        'gpu_extras', 'gpu_extras.batch', 'gpu_extras.presets',
        'blf', 'bmesh', 'addon_utils', 'idprop', 'aud',
    ]
    for name in stub_names:
        if name not in sys.modules:
            sys.modules[name] = MagicMock(name=name)
    # @persistent must stay a transparent decorator, or every decorated
    # handler imports as a MagicMock and can never be exercised in tests.
    sys.modules['bpy.app.handlers'].persistent = lambda func: func
    # Keep frequently patched RNA namespaces on the mock itself. Pytest
    # restores instance attributes from __dict__; deleting a dynamic
    # MagicMock child during teardown otherwise hides it from later tests.
    bpy = sys.modules['bpy']
    bpy.context = sys.modules['bpy.context']
    bpy.data = sys.modules['bpy.data']
    bpy.data.objects.get = MagicMock(name="bpy.data.objects.get")
    bpy.app.timers.is_registered = MagicMock(name="bpy.app.timers.is_registered")


_install_bpy_stubs()


def _preload_real_optional_modules():
    """Import the real Pillow/numpy before any test module can stub them.

    ``mixar.modules.testing.mock_bpy`` stubs "third-party modules that may not
    be available" only when they are ABSENT from ``sys.modules``, so whichever
    test imports it first decides whether PIL is real for the whole session.
    Collection order then silently decided whether the image tests ran against
    Pillow or against a MagicMock that hands back empty bytes. Importing the
    real packages here — conftest runs before any test module — makes the mock
    the fallback it was meant to be.
    """
    import importlib

    for name in ("numpy", "PIL", "PIL.Image", "PIL.ImageOps"):
        try:
            importlib.import_module(name)
        except ImportError:
            pass


_preload_real_optional_modules()


import pytest


@pytest.fixture(autouse=True)
def _reset_byok_credential_state():
    """Leave no BYOK state behind a test.

    `modules/byok/core/credential_state` is process-global. Several suites
    apply an ``byok_active: true`` payload and never clear it, and from then
    on every transport test ran with BYOK "active": `turn_transport._send`
    then resolves the device key on a worker thread (a real keyring read on
    the developer's machine) instead of dispatching synchronously, so sends
    that a test inspects right after the call had not happened yet. Reset
    after each test; the key-store user scope goes with it.
    """
    yield
    state = sys.modules.get("mixar.modules.byok.core.credential_state")
    if state is not None:
        try:
            state.clear()
        except Exception:  # noqa: BLE001 — never fail teardown over the mirror
            pass
    store = sys.modules.get("mixar.modules.byok.core.key_store")
    if store is not None:
        try:
            store.forget_user()
        except Exception:  # noqa: BLE001
            pass
