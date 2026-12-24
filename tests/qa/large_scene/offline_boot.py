# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Copied to a private PYTHONPATH as sitecustomize.py, before Blender loads startup scripts."""
import importlib.machinery
import os
import sys
import types


def offline(event, args):
    if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto"):
        address = args[0] if event == "socket.getaddrinfo" else args[-1]
        host = address[0] if isinstance(address, tuple) else address
        if host not in ("localhost", "127.0.0.1", "::1", None):
            raise OSError("large_scene runs offline")


def install():
    sys.addaudithook(offline)
    mode = os.environ["LARGE_SCENE_MODE"]
    if mode == "bare":
        # The installed startup package's register() is the entire Mixar entry point.
        mod = types.ModuleType("bootstrap")
        mod.__file__ = __file__
        mod.register = mod.unregister = lambda: None
        mod.benchmark_stub = True
        sys.modules["bootstrap"] = mod
    if mode == "mixar":
        # Includes bootstrap's explicit spec.loader.exec_module and ordinary imports.
        loader = importlib.machinery.SourceFileLoader
        original = loader.exec_module
        secrets = {}

        def load(self, module):
            original(self, module)
            name = module.__name__
            if name == "mixar.bootstrap.update_checker":
                module.register = module.unregister = lambda: None
                module.benchmark_offline = True
            elif name == "mixar.modules.space_mixie_chat.ui.operators.auth_ops":
                module.check_auth_on_startup = lambda *_: None
                module.benchmark_offline = True
            elif name == "mixar.modules.common.utils.credential_store":
                module._read_secret = secrets.get
                module.set_secret = lambda k, v: secrets.__setitem__(k, v) is None
                module.delete_secret = lambda k: (secrets.pop(k, None), True)[1]
            elif name == "mixar.bootstrap.generation_catalog_cache":
                module._start_background_fetch = lambda: None
        loader.exec_module = load
    sys.large_scene_mode = mode


if os.environ.get("LARGE_SCENE_MODE"):
    install()
