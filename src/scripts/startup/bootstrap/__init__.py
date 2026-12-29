# SPDX-FileCopyrightText: 2024 Mixar Authors
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Register Mixar bootstrap modules synchronously, then load the UI in batches."""

import importlib.util
import os
from pathlib import Path
import sys
import time

# Import logging configuration
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from mixar.config.logging_config import get_logger
from mixar import startup_cache, startup_discovery

logger = get_logger(__name__)

_loaded_bootstrap_modules = []
_loaded_ui_modules = []

# --- Deferred UI loading state ---
_ui_files_queue = []
_ui_queue_index = 0
_ui_failed_modules = []
_ui_modules_path = None
_ui_loading_complete = False
# A single module can exceed this budget. Yield between modules.
_UI_BATCH_BUDGET_MS = 4
_cache_stop = None


def _get_mixar_path():
    return Path(__file__).parent.parent.parent / "mixar"


def _setup_mixar_packages():
    """Register synthetic packages and return the ordered UI queue."""
    return startup_discovery.setup(_get_mixar_path())


def _load_bootstrap_file(py_file):
    name = py_file.stem
    full_name = f"mixar.bootstrap.{name}"
    spec = importlib.util.spec_from_file_location(full_name, py_file)
    module = importlib.util.module_from_spec(spec)
    module.__mixar_module_name__ = name
    module.__mixar_file_path__ = str(py_file)
    # Publish before exec so bootstrap imports share the same module state.
    sys.modules[full_name] = module
    spec.loader.exec_module(module)
    if callable(getattr(module, 'register', None)):
        module.register()
        _loaded_bootstrap_modules.append(module)


def _load_bootstrap_modules():
    """Run startup modules in name order. Retry deferred dependencies once."""
    bootstrap_path = _get_mixar_path() / "bootstrap"
    failed = []
    for path in sorted(bootstrap_path.glob("*.py"), key=lambda p: p.name):
        if path.name.startswith("__"):
            continue
        try:
            _load_bootstrap_file(path)
        except (ImportError, AttributeError) as exc:
            failed.append((path, exc))
            logger.warning("Bootstrap module %s deferred: %s", path.stem, exc)
        except Exception:
            logger.exception("Failed to load bootstrap module %s", path.stem)

    for path, original_error in failed:
        try:
            _load_bootstrap_file(path)
        except Exception:
            logger.exception("Bootstrap module %s failed on retry. Original: %s",
                             path.stem, original_error)


def _stop_cache_worker():
    global _cache_stop
    if _cache_stop is not None:
        _cache_stop.set()
        _cache_stop = None


def _register_single_ui_module(ui_file, modules_path):
    """Load and register a single UI module file.

    exec_module and register() are intentionally kept together in one call so
    that class objects created during exec are the same objects passed to
    bpy.utils.register_class — avoiding the class-identity mismatch that
    occurs when the two phases are separated across threads.
    """
    import bpy
    relative_path = ui_file.relative_to(modules_path)
    module_parts = list(relative_path.parts[:-1]) + [relative_path.stem]
    module_name = ".".join(module_parts)

    try:
        full_module_name = f"mixar.modules.{module_name}"

        module = sys.modules.get(full_module_name)
        if module is not None:
            # Already imported — either synchronously by a mixar.bootstrap
            # module (agent_bubble, workflow, ...) or as a dependency of a
            # previously loaded UI file (e.g. moodboard's ui/operators/
            # __init__.py imports every sibling ops file). Re-executing the
            # file would mint NEW class objects with the same bl_idnames;
            # register_class() then replaces the originals by unregistering
            # them, which frees their wmOperatorTypes while already-drawn
            # buttons still point at them — hovering such a button segfaults
            # in tooltip creation (but->optype->idname use-after-free).
            # Reuse the live module and only register what's missing.
            module.__mixar_module_name__ = module_name
            module.__mixar_file_path__ = str(ui_file)
            existing_classes = getattr(module, 'classes', None)
            if isinstance(existing_classes, (list, tuple)) and existing_classes and all(
                getattr(cls, 'is_registered', False) for cls in existing_classes
            ):
                logger.debug("UI module already registered, skipping: %s", module_name)
                return
        else:
            spec = importlib.util.spec_from_file_location(full_module_name, ui_file)
            module = importlib.util.module_from_spec(spec)

            module.__mixar_module_name__ = module_name
            module.__mixar_file_path__ = str(ui_file)

            # Add to sys.modules BEFORE executing so relative imports work
            sys.modules[full_module_name] = module

            try:
                spec.loader.exec_module(module)
            except BaseException:
                # Drop the half-executed module, as importlib does: left in
                # sys.modules, the retry pass would reuse a shell with no
                # register()/classes (its properties never registered), and
                # every later `from <it> import name` would raise ImportError.
                sys.modules.pop(full_module_name, None)
                raise

        # Product analytics wraps Mixar-owned operator classes before Blender
        # registers them. It records only operator identity/success, never RNA
        # arguments (which may contain prompts, paths, or scene content).
        try:
            from mixar.modules.common.analytics import instrument_operator_classes
            instrument_operator_classes(getattr(module, 'classes', ()))
        except Exception as analytics_error:
            logger.debug("Operator analytics unavailable for %s: %s",
                         module_name, analytics_error)

        if hasattr(module, 'register') and callable(module.register):
            module.register()
            _loaded_ui_modules.append(module)
            logger.debug("✓ Registered UI module: %s", module_name)
        elif hasattr(module, 'classes') and isinstance(module.classes, (list, tuple)):
            registered_count = 0
            for cls in module.classes:
                if getattr(cls, 'is_registered', False):
                    continue
                try:
                    bpy.utils.register_class(cls)
                    registered_count += 1
                except ValueError as e:
                    if "already registered" not in str(e):
                        logger.warning("✗ Failed to register class %s: %s", cls.__name__, e)
                except Exception as e:
                    logger.error("✗ Error registering class %s: %s", cls.__name__, e)

            if registered_count > 0:
                _loaded_ui_modules.append(module)
                logger.debug("✓ Registered %d/%d classes from: %s",
                            registered_count, len(module.classes), module_name)
        else:
            logger.debug("⚠ UI module %s has no register() function or classes list", module_name)

    except (ImportError, AttributeError, OSError) as e:
        # OSError: a transient failure reading the file or its bytecode.
        _ui_failed_modules.append((ui_file, e))
        logger.warning("UI module %s deferred: %s: %s", module_name, type(e).__name__, e)
    except Exception as e:
        logger.error("✗ Failed to load UI module %s: %s", module_name, e, exc_info=True)


def _retry_failed_ui_modules():
    """Retry loading UI modules deferred by a load-order or transient read error.

    Two-pass design (intentional):
      Pass 1 — snapshot _ui_failed_modules into retry_list, then clear it so
               _register_single_ui_module can freely re-append new failures.
      Pass 2 — iterate retry_list and call _register_single_ui_module; any
               modules that still fail are re-appended to the (now empty)
               _ui_failed_modules, then logged and cleared below.
    This avoids modifying the list we're iterating over.
    """
    if not _ui_failed_modules:
        return

    logger.debug("Retrying %d deferred UI module(s)...", len(_ui_failed_modules))
    retry_list = list(_ui_failed_modules)
    _ui_failed_modules.clear()  # Pass 1: clear so re-failures can be collected fresh

    for ui_file, _ in retry_list:  # Pass 2: attempt each deferred module once more
        _register_single_ui_module(ui_file, _ui_modules_path)

    # Log any modules that still failed after retry, with the retry's traceback
    # and the first failure (so far only a WARNING, which Prod does not log).
    first_errors = dict(retry_list)
    for ui_file, error in _ui_failed_modules:
        dotted_name = ".".join(ui_file.relative_to(_ui_modules_path).with_suffix("").parts)
        logger.error("✗ Failed to load UI module %s after retry: %s (first failure: %r)",
                     dotted_name, error, first_errors.get(ui_file), exc_info=error)
    _ui_failed_modules.clear()


def _load_ui_batch_tick():
    """Timer callback: load UI modules in time-budgeted batches.

    Returns 0.0 to be called again next frame, or None to stop.
    An unhandled exception would cause Blender to silently unregister the timer,
    leaving UI loading permanently incomplete — the broad try/except prevents that.
    """
    global _ui_queue_index, _ui_loading_complete

    try:
        budget = _UI_BATCH_BUDGET_MS / 1000.0
        start = time.perf_counter()
        total = len(_ui_files_queue)

        while _ui_queue_index < total and (time.perf_counter() - start) < budget:
            ui_file = _ui_files_queue[_ui_queue_index]
            _ui_queue_index += 1
            _register_single_ui_module(ui_file, _ui_modules_path)

        if _ui_queue_index < total:
            # More files to process — schedule next frame
            return 0.0

        # All files processed — run retry pass and mark complete
        _stop_cache_worker()
        _retry_failed_ui_modules()
        _ui_loading_complete = True
        logger.debug("Deferred UI loading complete (%d modules registered)", len(_loaded_ui_modules))
        return None

    except Exception as e:
        _stop_cache_worker()
        logger.error("UI batch tick failed — deferred loading may be incomplete: %s", e, exc_info=True)
        return None  # Stop the timer; partial loading is better than a crash loop


def _initialize_theme_defaults():
    """Initialize default theme colors for Mixie Chat"""
    import bpy
    try:
        theme = bpy.context.preferences.themes[0]
        # Migrate only absent legacy fields; never replace saved theme edits.
        if not any(theme.mixie_chat.chat_bubble_hover):
            theme.mixie_chat.chat_bubble_hover = (47/255, 89/255, 47/255, 38/255)
        if not any(theme.mixie_chat.chat_history_row_hover):
            theme.mixie_chat.chat_history_row_hover = (1.0, 1.0, 1.0, 18/255)
        logger.debug("Initialized mixie chat theme colors")
    except Exception as e:
        logger.debug("Could not initialize theme defaults: %s", e)


def _share_bytecode_rule_with_children():
    """Put the app's bytecode rule in ``os.environ`` for child Pythons.

    ``bpy_mixar_pycache.hh`` exports ``PYTHONPYCACHEPREFIX`` (with no cache,
    ``PYTHONDONTWRITEBYTECODE``) before Python starts. On Windows that is
    ``SetEnvironmentVariableW``, which the CRT environment ``os.environ`` is
    built from never sees, so a child started with ``env=dict(os.environ)``
    wrote ``__pycache__`` into the install directory. Elsewhere the same value
    is already there. Runs first in ``register``, before any Mixar code.
    """
    try:
        if sys.pycache_prefix:
            os.environ["PYTHONPYCACHEPREFIX"] = sys.pycache_prefix
        elif sys.dont_write_bytecode:
            os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    except Exception as e:
        logger.warning("Could not share the bytecode cache with child Pythons: %s", e)


def register():
    """Register all Mixar modules automatically.

    Register property groups and core systems before scheduling UI batches.
    """
    global _ui_modules_path, _ui_queue_index, _ui_loading_complete, _UI_BATCH_BUDGET_MS
    global _cache_stop
    logger.debug("Registering Mixar modular system")
    _share_bytecode_rule_with_children()

    try:
        import bpy
        import json as _json

        # Read tunable parameters from config (per CLAUDE.md: env vars go in mixar.json).
        # Path is relative to __file__ (startup/bootstrap/__init__.py); 4 parents reaches
        # the directory that contains both scripts/ and config/ in the Blender install.
        # bpy.utils.resource_path('LOCAL') is the user data dir and would never find this file.
        try:
            _cfg_path = Path(__file__).parent.parent.parent.parent / 'config' / 'mixar.json'
            with open(_cfg_path, 'r') as _f:
                _cfg = _json.load(_f)
            _UI_BATCH_BUDGET_MS = _cfg.get('performance', {}).get('ui_batch_budget_ms', 4)
        except Exception:
            pass  # Keep module-level default

        # 0. Set up mixar packages in sys.modules first (required for relative imports)
        _stop_cache_worker()
        ui_files = _setup_mixar_packages()

        # 0b. Trust store + proxy. Must precede every bootstrap module: the
        # OS trust store is installed by replacing ssl.SSLContext, which only
        # affects contexts created afterwards, and the proxy is exported via
        # the environment that each HTTP/WebSocket client reads at connect.
        try:
            from mixar.modules.common.network import configure_network
            configure_network()
        except Exception as e:
            logger.error(
                "Network configuration failed; continuing with library defaults: %s",
                e, exc_info=True,
            )

        # 1. Register bootstrap modules synchronously.
        _load_bootstrap_modules()

        # 1b. Register versioning handlers (must be before UI so migrations run early)
        try:
            from mixar.modules.common.versioning.handlers import register as register_versioning
            register_versioning()
        except Exception as e:
            logger.warning("Failed to register versioning handlers: %s", e)

        # 2. Register the ordered UI queue in time-budgeted batches.
        _ui_modules_path = _get_mixar_path() / "modules"

        if ui_files:
            _ui_files_queue.clear()  # Prevent double-registration on addon reload
            _ui_files_queue.extend(ui_files)
            _ui_queue_index = 0
            _ui_loading_complete = False

            logger.debug(
                "Scheduling deferred loading of %d UI modules (%d ms/frame budget)",
                len(ui_files), _UI_BATCH_BUDGET_MS,
            )
            try:
                _cache_stop = startup_cache.prepare(ui_files, _ui_modules_path, lambda: _ui_queue_index)
            except Exception:
                logger.debug("Skipping UI cache preparation", exc_info=True)
            bpy.app.timers.register(
                _load_ui_batch_tick, first_interval=0.0, persistent=True
            )
        else:
            _ui_loading_complete = True
            logger.debug("No UI modules found")

        # 3. Initialize theme defaults
        _initialize_theme_defaults()

        # 4. Start API background infrastructure
        try:
            from mixar.modules.common.api import start_executor, start_api_processor
            start_executor()
            start_api_processor()
            logger.debug("API background infrastructure started")
        except Exception as e:
            logger.warning("Failed to start API infrastructure: %s", e)

        logger.debug("Mixar registration started (UI loading deferred)")

    except Exception as e:
        _stop_cache_worker()
        logger.error("Failed to register Mixar system: %s", e, exc_info=True)


def unregister():
    """Unregister all Mixar modules"""
    global _ui_loading_complete, _ui_queue_index
    logger.debug("Unregistering Mixar modular system")

    try:
        _stop_cache_worker()
        # 0a. Cancel deferred UI loading timer if still running
        if not _ui_loading_complete:
            try:
                import bpy
                if bpy.app.timers.is_registered(_load_ui_batch_tick):
                    bpy.app.timers.unregister(_load_ui_batch_tick)
                    logger.debug("Cancelled deferred UI module loading")
            except Exception:
                pass

        # Always clean up deferred state so register() starts fresh on the next call
        _ui_files_queue.clear()
        _ui_failed_modules.clear()
        _ui_queue_index = 0
        _ui_loading_complete = False

        # 0b. Unregister versioning handlers
        try:
            from mixar.modules.common.versioning.handlers import unregister as unregister_versioning
            unregister_versioning()
        except Exception as e:
            logger.warning("Failed to unregister versioning handlers: %s", e)

        # 0c. Stop API background infrastructure first
        try:
            from mixar.modules.common.api import stop_api_processor, stop_executor
            stop_api_processor()
            stop_executor()
            logger.debug("API background infrastructure stopped")
        except Exception as e:
            logger.warning("Failed to stop API infrastructure: %s", e)

        # Unregister UI modules first (in reverse order)
        if _loaded_ui_modules:
            logger.debug("Unregistering %d UI modules...", len(_loaded_ui_modules))
            for module in reversed(_loaded_ui_modules):
                module_name = getattr(module, '__mixar_module_name__', getattr(module, '__name__', 'unknown'))
                if hasattr(module, 'unregister') and callable(module.unregister):
                    try:
                        logger.debug("Calling unregister() for UI module: %s", module_name)
                        module.unregister()
                        logger.debug("✓ Successfully unregistered UI module: %s", module_name)
                    except Exception as e:
                        logger.error("✗ Error unregistering UI module %s: %s", module_name, e)
                elif hasattr(module, 'classes') and isinstance(module.classes, (list, tuple)):
                    import bpy
                    unregistered_count = 0
                    logger.debug("Unregistering %d classes from module %s:", len(module.classes), module_name)
                    try:
                        for cls in reversed(module.classes):
                            try:
                                logger.debug("  Unregistering class: %s", cls.__name__)
                                if hasattr(cls, 'is_registered') and cls.is_registered:
                                    bpy.utils.unregister_class(cls)
                                    unregistered_count += 1
                                    logger.debug("  ✓ Successfully unregistered: %s", cls.__name__)
                                else:
                                    logger.debug("  ⚠ Class %s not registered or no is_registered attr", cls.__name__)
                            except Exception as e:
                                logger.warning("  ✗ Failed to unregister class %s: %s", cls.__name__, e)

                        if unregistered_count > 0:
                            logger.debug("✓ Successfully unregistered %d/%d classes from UI module: %s",
                                        unregistered_count, len(module.classes), module_name)
                        else:
                            logger.debug("⚠ No classes to unregister in UI module: %s", module_name)
                    except Exception as e:
                        logger.error("✗ Error unregistering UI module %s: %s", module_name, e)
                else:
                    logger.debug("⚠ UI module %s has no classes list or unregister function", module_name)

        # Unregister bootstrap modules (in reverse order)
        if _loaded_bootstrap_modules:
            logger.debug("Unregistering %d bootstrap modules...", len(_loaded_bootstrap_modules))
            for module in reversed(_loaded_bootstrap_modules):
                module_name = getattr(module, '__mixar_module_name__', getattr(module, '__name__', 'unknown'))
                if hasattr(module, 'unregister') and callable(module.unregister):
                    try:
                        logger.debug("Calling unregister() for bootstrap module: %s", module_name)
                        module.unregister()
                        logger.debug("✓ Successfully unregistered bootstrap module: %s", module_name)
                    except Exception as e:
                        logger.error("✗ Error unregistering bootstrap module %s: %s", module_name, e)
                else:
                    logger.debug("⚠ Bootstrap module %s has no unregister function", module_name)

        # Clear module lists
        _loaded_bootstrap_modules.clear()
        _loaded_ui_modules.clear()

        logger.debug("Mixar modular system unregistration completed")

    except Exception as e:
        logger.error("Error during Mixar system unregistration: %s", e)


# Export classes for Blender registration system
classes = []
