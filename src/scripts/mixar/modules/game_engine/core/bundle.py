# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The build folder (contract section 2): plain files, no ``bpy``.

``assemble`` puts the runtime, the page, the manifest and the scripts beside a
``scene.glb`` that is already there, then checks the whole folder against the
play host's limits. A folder that fails is never made current.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import shutil
import zipfile

from ..constants import (
    DEFAULT_ACCENT, DEFAULT_BACKGROUND, ENGINE_VERSION, FILE_NAME_PATTERN, INDEX_FILE, MANIFEST_FILE,
    MAX_BUILD_BYTES, MAX_FILES, REQUIRED_RUNTIME_FILES, RUNTIME_DIRECTORY, RUNTIME_INDEX_FILE, TEMPLATE_FILE,
)
from .game_scripts import file_name
from .params import GameError
from .schema import is_colour

_PLACEHOLDER = re.compile(r"\{\{([A-Z_]+)\}\}")
_REINSTALL = "This copy of Mixar has an incomplete game engine; reinstall or update the app."


def runtime_directory() -> str:
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), RUNTIME_DIRECTORY)


def load_runtime(directory: str) -> dict:
    """``{engine, files: {name: (bytes, sha256)}, mark}`` of the shipped runtime,
    checked against what is really there. Raises GameError."""
    try:
        with open(os.path.join(directory, RUNTIME_INDEX_FILE), encoding="utf-8") as handle:
            raw = handle.read()
        index = json.loads(raw)
        files = {str(name): (int(entry["bytes"]), str(entry["sha256"])) for name, entry in index["files"].items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise GameError(f"The game engine's files are missing. {_REINSTALL}") from None
    missing = [name for name in REQUIRED_RUNTIME_FILES if name not in files]
    for name, (size, _sha) in files.items():
        path = os.path.join(directory, name)
        if not re.match(FILE_NAME_PATTERN, name) or not os.path.isfile(path) or os.path.getsize(path) != size:
            missing.append(name)
    if missing:
        raise GameError(f"Game engine files are missing or damaged: {', '.join(sorted(set(missing))[:5])}. "
                        f"{_REINSTALL}")
    return {"engine": str(index.get("engine") or ENGINE_VERSION), "files": files,
            "mark": hashlib.sha256(raw.encode()).hexdigest()}


def render_index(template: str, *, title: str, theme: dict, scripts: list, engine: str) -> str:
    """``index.html``. One pass over the template, so nothing a user typed is
    ever read as a placeholder; the title is escaped and a colour must be one."""
    def colour(name, default):
        value = theme.get(name)
        return value if is_colour(value) else default

    values = {
        "TITLE": html.escape(title, quote=True),
        "ENGINE_VERSION": html.escape(engine, quote=True),
        "THEME_BACKGROUND": colour("background", DEFAULT_BACKGROUND),
        "THEME_ACCENT": colour("accent", DEFAULT_ACCENT),
        "MODULEPRELOAD": "\n".join(f'<link rel="modulepreload" href="./{name}">' for name in scripts),
    }
    unknown = set(_PLACEHOLDER.findall(template)) - set(values)
    if unknown or "{{TITLE}}" not in template:
        raise GameError(f"The game engine's page template does not match this version. {_REINSTALL}")
    return _PLACEHOLDER.sub(lambda match: values[match.group(1)], template)


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while block := handle.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def _write_text(folder: str, name: str, text: str) -> None:
    with open(os.path.join(folder, name), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def assemble(folder: str, runtime_dir: str, runtime: dict, manifest: dict, scripts: dict) -> list:
    """Fill ``folder``; returns its files as ``[(name, bytes, sha256)]``."""
    for name in runtime["files"]:
        if name != TEMPLATE_FILE:
            shutil.copyfile(os.path.join(runtime_dir, name), os.path.join(folder, name))
    script_files = [file_name(name) for name in sorted(scripts)]
    with open(os.path.join(runtime_dir, TEMPLATE_FILE), encoding="utf-8") as handle:
        template = handle.read()
    _write_text(folder, INDEX_FILE, render_index(
        template, title=manifest["title"], theme=manifest.get("theme") or {}, scripts=script_files,
        engine=runtime["engine"]))
    for name in sorted(scripts):
        _write_text(folder, file_name(name), scripts[name])
    _write_text(folder, MANIFEST_FILE, json.dumps(manifest, ensure_ascii=False, indent=1, allow_nan=False))
    return check_folder(folder, runtime["files"])


def check_folder(folder: str, known: dict) -> list:
    """The folder's files within the play host's limits, else GameError.
    ``known``: files whose hash is already known, ``{name: (bytes, sha256)}``."""
    names = sorted(os.listdir(folder))
    bad = [name for name in names if not re.match(FILE_NAME_PATTERN, name)
           or not os.path.isfile(os.path.join(folder, name))]
    if bad:
        raise GameError(f"These cannot be in a game folder: {', '.join(bad[:5])}.")
    if len(names) > MAX_FILES:
        raise GameError(f"The game has {len(names)} files; the limit is {MAX_FILES}. Join some scripts.")
    sizes = {name: os.path.getsize(os.path.join(folder, name)) for name in names}
    total = sum(sizes.values())
    if total > MAX_BUILD_BYTES:
        largest = max(sizes, key=sizes.get)
        raise GameError(f"The game is {total / 1e6:.0f} MB; the limit is {MAX_BUILD_BYTES / 1e6:.0f} MB. The largest "
                        f"file is {largest} ({sizes[largest] / 1e6:.0f} MB): use smaller textures and fewer triangles.")
    return [(name, sizes[name], known[name][1] if known.get(name, (None,))[0] == sizes[name]
             else sha256_file(os.path.join(folder, name))) for name in names]


def write_zip(folder: str, files: list, target: str) -> None:
    """The folder as a zip that unpacks to a playable site. Written beside its
    final name and renamed, so a half-written file never has it."""
    part = target + ".part"
    try:
        with zipfile.ZipFile(part, "w") as archive:
            for name, _size, _sha in files:
                stored = name.endswith((".glb", ".wasm", ".png", ".jpg", ".webp", ".mp3", ".ogg"))
                archive.write(os.path.join(folder, name), name,
                              zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED)
        os.replace(part, target)
    except BaseException:
        if os.path.exists(part):
            os.remove(part)
        raise
