# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Copy discovered plugins into Mixar and enable the selected ones.

Flow (all steps resilient — one bad plugin never aborts the batch). Copying
can take seconds, so the three stages are separate: :func:`resolve_targets`
and :func:`enable_steps` need Blender's main thread, :func:`copy_all` runs on
any thread. :func:`import_all` is the three in a row.

1. Copy every discovered plugin's files into Mixar's user tree. Add-ons
   go to ``user_resource('SCRIPTS')/addons``; extensions are consolidated
   into Mixar's ``user_default`` extension repo dir. Already-present
   plugins are left untouched (idempotent).
2. Refresh: ``bpy.utils.refresh_script_paths()`` so a just-created
   addons dir is importable, ``preferences.addon_refresh`` for add-ons,
   and the *offline*
   ``extensions.repo_refresh_all`` so copied extension packages are
   scanned from their local ``blender_manifest.toml`` (no network).
3. Enable each plugin whose checkbox is ticked via ``addon_utils.enable``.
4. Persist with ``wm.save_userpref``.

Returns an :class:`ImportSummary` the operator surfaces as a popup and
mirrors back into the checklist rows.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

import addon_utils
import bpy

from mixar.config.logging_config import get_logger
from mixar.modules.common.i18n import n_, rpt_

from ..constants import (
    DEFAULT_USER_REPO,
    ENABLE_FAILED,
    ENABLE_OK,
    ENABLE_SKIPPED,
    EXTENSION_MODULE_PREFIX,
    KIND_EXTENSION,
    STATUS_EXISTS,
    STATUS_FAILED,
    STATUS_IMPORTED,
)
from .enumerate import PluginInfo

logger = get_logger(__name__)

# Never copy compiled-python cruft along with a plugin's sources.
_COPY_IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")


@dataclass
class ItemOutcome:
    """Per-plugin result threaded back to the checklist row."""

    name: str
    kind: str
    import_status: str            # STATUS_IMPORTED | STATUS_EXISTS | STATUS_FAILED
    enable_status: str = ""       # ENABLE_OK | ENABLE_SKIPPED | ENABLE_FAILED | ""
    message: str = ""


@dataclass
class ImportSummary:
    imported: int = 0
    already_present: int = 0
    failed: int = 0
    enabled: int = 0
    enable_failed: int = 0
    items: list[ItemOutcome] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Mixar target directories
# ---------------------------------------------------------------------------


class PluginImportUnavailable(RuntimeError):
    """A Mixar user directory could not be resolved."""


def _require_dir(raw: str, failure: str) -> Path:
    """Turn a ``user_resource`` result into a Path, refusing the empty string.

    An unresolved ``user_resource`` can return ``""``. Converting that to
    ``Path(".")`` would silently copy plugins into the process working directory.
    """
    if not raw:
        raise PluginImportUnavailable(rpt_(failure))
    return Path(raw)


def mixar_addons_dir() -> Path:
    """Mixar's user add-ons dir (``.../Mixar/5.0/scripts/addons``)."""
    return _require_dir(
        bpy.utils.user_resource("SCRIPTS", path="addons"),
        n_("Could not create Mixar's add-ons directory — check permissions on your "
           "user profile folder."),
    )


def target_extension_repo() -> tuple[str, Path]:
    """Resolve the Mixar extension repo to import into.

    Prefers the standard local ``user_default`` repo; otherwise the first
    non-remote USER-source repo. Falls back to synthesising the
    ``user_default`` path under ``user_resource('EXTENSIONS')`` if no repo
    is registered (enable may then be a no-op, but the files still land).
    Returns ``(repo_module, repo_directory)``.
    """
    repos = getattr(bpy.context.preferences.extensions, "repos", None) or []

    preferred = None
    fallback = None
    for repo in repos:
        if getattr(repo, "source", "USER") != "USER":
            continue
        if getattr(repo, "use_remote_url", False):
            continue
        directory = getattr(repo, "directory", "") or ""
        if not directory:
            continue
        if repo.module == DEFAULT_USER_REPO:
            preferred = (repo.module, Path(directory))
            break
        if fallback is None:
            fallback = (repo.module, Path(directory))

    chosen = preferred or fallback
    if chosen is None:
        # No usable repo registered — synthesise the default path.
        path = _require_dir(
            bpy.utils.user_resource("EXTENSIONS", path=DEFAULT_USER_REPO),
            n_("Could not create Mixar's extensions directory — check permissions on "
               "your user profile folder."),
        )
        return DEFAULT_USER_REPO, path

    return chosen


def _extension_module_id(repo_module: str, pkg_id: str) -> str:
    return f"{EXTENSION_MODULE_PREFIX}.{repo_module}.{pkg_id}"


# ---------------------------------------------------------------------------
# Copy one plugin in
# ---------------------------------------------------------------------------


def _copy_in(src: Path, dst: Path, is_dir: bool) -> str:
    """Copy ``src`` → ``dst``. Returns STATUS_EXISTS if already there."""
    if dst.exists():
        return STATUS_EXISTS
    dst.parent.mkdir(parents=True, exist_ok=True)
    if is_dir:
        shutil.copytree(src, dst, ignore=_COPY_IGNORE)
    else:
        shutil.copy2(src, dst)
    return STATUS_IMPORTED


def _import_one(info: PluginInfo, targets: Targets) -> tuple[ItemOutcome, str | None]:
    """Copy a single plugin. Returns (outcome, enable_module_id | None)."""
    extension = info.kind == KIND_EXTENSION
    directory = targets.repo_dir if extension else targets.addons_dir
    if directory is None:
        error = targets.repo_error if extension else targets.addons_error
        return ItemOutcome(info.name, info.kind, STATUS_FAILED, message=error), None
    try:
        suffix = "" if info.is_dir else ".py"
        status = _copy_in(info.path, directory / f"{info.name}{suffix}", info.is_dir)
        enable_id = _extension_module_id(targets.repo_module, info.name) if extension else info.name
        return ItemOutcome(info.name, info.kind, status), enable_id
    except Exception as exc:  # noqa: BLE001 — one plugin must not abort the batch
        logger.error("Failed to import plugin %s: %s", info.name, exc)
        return ItemOutcome(info.name, info.kind, STATUS_FAILED, message=str(exc)), None


# ---------------------------------------------------------------------------
# Stages
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Targets:
    """Where plugins are copied to, or why they cannot be."""

    addons_dir: Path | None = None
    repo_module: str = ""
    repo_dir: Path | None = None
    addons_error: str = ""
    repo_error: str = ""


def resolve_targets() -> Targets:
    """Read both paths independently from bpy. The copy worker creates them."""
    addons_error = repo_error = ""
    try:
        addons_dir = mixar_addons_dir()
    except (OSError, RuntimeError) as exc:
        addons_dir = None
        addons_error = str(exc) or type(exc).__name__
    try:
        repo_module, repo_dir = target_extension_repo()
    except (OSError, RuntimeError) as exc:
        repo_module, repo_dir = "", None
        repo_error = str(exc) or type(exc).__name__
    return Targets(addons_dir, repo_module, repo_dir, addons_error, repo_error)


def copy_all(
    plugins: list[PluginInfo], targets: Targets
) -> tuple[ImportSummary, dict[str, str]]:
    """Copy every plugin in. Returns the summary and plugin name → enable id."""
    summary = ImportSummary()
    enable_ids: dict[str, str] = {}
    for info in plugins:
        outcome, enable_id = _import_one(info, targets)
        summary.items.append(outcome)
        if outcome.import_status == STATUS_IMPORTED:
            summary.imported += 1
        elif outcome.import_status == STATUS_EXISTS:
            summary.already_present += 1
        else:
            summary.failed += 1
        if enable_id is not None:
            enable_ids[info.name] = enable_id
    return summary, enable_ids


def enable_steps(summary: ImportSummary, enable_ids: dict[str, str], selection: dict[str, bool]):
    """Enable the ticked plugins that copied in, one per step. Main thread only.

    A generator, so the caller can let the app breathe between two add-ons.
    """
    copied = [o for o in summary.items if o.import_status != STATUS_FAILED]
    if copied:
        # Freshly-copied plugins must be visible before the first enable.
        _refresh(any(o.kind == KIND_EXTENSION for o in copied))
        yield  # Leave the first add-on's registration for its own timer pass.
    for outcome in copied:
        if not selection.get(outcome.name, False):
            outcome.enable_status = ENABLE_SKIPPED
            continue
        module_id = enable_ids.get(outcome.name)
        if module_id is None:
            outcome.enable_status = ENABLE_FAILED
            summary.enable_failed += 1
            continue
        ok, err = _enable(module_id)
        if ok:
            outcome.enable_status = ENABLE_OK
            summary.enabled += 1
        else:
            outcome.enable_status = ENABLE_FAILED
            summary.enable_failed += 1
            outcome.message = err or rpt_("enable failed (may be incompatible with Blender 5.0)")
        yield

    logger.info(
        "Plugin import: %d imported, %d already present, %d failed, "
        "%d enabled, %d enable-failed",
        summary.imported, summary.already_present, summary.failed,
        summary.enabled, summary.enable_failed,
    )


def import_all(plugins: list[PluginInfo], selection: dict[str, bool]) -> ImportSummary:
    """Import every plugin in ``plugins``; enable those ticked in ``selection``.

    ``selection`` maps ``PluginInfo.name`` → enable-after-import bool.
    """
    summary, enable_ids = copy_all(plugins, resolve_targets())
    for _step in enable_steps(summary, enable_ids, selection):
        pass
    if summary.enabled:
        save_userpref()
    return summary


def _refresh(any_extension: bool) -> None:
    """Make freshly-copied plugins importable, then rescan their metadata.

    ``refresh_script_paths()`` is the ONLY thing that appends Mixar's user
    ``scripts/addons`` to ``sys.path`` (it is the sole caller of
    ``addon_utils.paths()`` for that purpose). On a fresh profile that
    directory does not exist at startup, so ``addon_utils.paths()`` skipped
    it and nothing put it on the path. The copy worker may have created
    it moments ago in :func:`_copy_in`. Without this
    call every legacy add-on copies in fine and then fails to enable with a
    ModuleNotFoundError, because ``preferences.addon_refresh`` runs only
    ``addon_utils.modules_refresh()``, which rebuilds the bl_info cache and
    never touches ``sys.path``. Blender's own ``PREFERENCES_OT_addon_install``
    calls it for exactly this reason.

    Platform-neutral, and needed on all three: the missing-directory case is
    identical for ``%APPDATA%/Mixar/5.0/scripts/addons`` on Windows and
    ``~/.config/Mixar/5.0/scripts/addons`` on Linux.
    """
    try:
        bpy.utils.refresh_script_paths()
    except Exception as exc:  # noqa: BLE001
        logger.error("refresh_script_paths failed: %s", exc)
    try:
        bpy.ops.preferences.addon_refresh()
    except Exception as exc:  # noqa: BLE001
        logger.error("addon_refresh failed: %s", exc)
    if any_extension:
        try:
            # Offline rescan of local package manifests — no network.
            bpy.ops.extensions.repo_refresh_all()
        except Exception as exc:  # noqa: BLE001
            logger.error("repo_refresh_all failed: %s", exc)


def _enable(module_id: str) -> tuple[bool, str]:
    """Enable one plugin. Returns (ok, error_message).

    ``addon_utils.enable`` does NOT propagate the failure: its default
    ``handle_error`` prints a traceback and it returns ``None``. So an
    incompatible ``blender_version_min``, a broken ``register()`` or a
    missing dependency all reached the panel as the generic "add-on not
    found after import". Passing our own handler captures the real reason
    so the row can show it without sending the user to the console.
    """
    captured: list[str] = []

    def _capture(exc: BaseException) -> None:
        captured.append(f"{type(exc).__name__}: {exc}")
        logger.error("Enable failed for %s: %s", module_id, exc)

    try:
        mod = addon_utils.enable(
            module_id, default_set=True, persistent=True, handle_error=_capture
        )
    except Exception as exc:  # noqa: BLE001 — one plugin must not abort the batch
        logger.error("Enable failed for %s: %s", module_id, exc)
        return False, f"{type(exc).__name__}: {exc}"
    if mod is not None:
        return True, ""
    if captured:
        return False, captured[0]
    return False, "add-on not found after import"


def save_userpref() -> None:
    try:
        bpy.ops.wm.save_userpref()
    except Exception as exc:  # noqa: BLE001
        logger.error("save_userpref failed: %s", exc)
