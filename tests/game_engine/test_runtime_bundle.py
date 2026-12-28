# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The built game runtime that ships in the app matches its sources.

``game_runtime/build.mjs`` writes ``game_engine/runtime/`` and its
``runtime.json``. The directory is committed, so a source change without
``cd game_runtime && npm run build`` must fail here, not in a user's game.
"""

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SOURCES = REPO / "game_runtime"
RUNTIME = REPO / "src/scripts/mixar/modules/game_engine/runtime"
REBUILD = "run `cd game_runtime && npm run build`"

EXPECTED_FILES = {
    "THIRD-PARTY-NOTICES.txt",
    "draco_decoder.wasm",
    "draco_wasm_wrapper.js",
    "engine.js",
    "index.template.html",
    "rapier.js",
    "three.core.js",
    "three.tsl.js",
    "three.webgpu.js",
}
# docs/modules/game-engine.md, section 2: what the play host accepts.
FILE_NAME = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9._-]{0,127}$")
IMPORT_MAP = {
    "three": "./three.webgpu.js",
    "three/webgpu": "./three.webgpu.js",
    "three/tsl": "./three.tsl.js",
    "@dimforge/rapier3d-compat": "./rapier.js",
    "mixar": "./engine.js",
}
PLACEHOLDERS = {"TITLE", "THEME_BACKGROUND", "THEME_ACCENT", "MODULEPRELOAD", "ENGINE_VERSION"}


@pytest.fixture(scope="module")
def info():
    path = RUNTIME / "runtime.json"
    assert path.is_file(), f"{path} is missing; {REBUILD}"
    return json.loads(path.read_text(encoding="utf-8"))


def _text(name):
    return (RUNTIME / name).read_text(encoding="utf-8")


def _source_hash():
    """The same hash as ``sourceHash()`` in ``build.mjs``."""
    files = [path for path in (SOURCES / "src").rglob("*.js") if path.is_file()]
    files.append(SOURCES / "template/index.template.html")
    digest = hashlib.sha256()
    for name in sorted(path.relative_to(SOURCES).as_posix() for path in files):
        text = (SOURCES / name).read_bytes().replace(b"\r\n", b"\n")
        digest.update(name.encode() + b"\0" + text + b"\0")
    return digest.hexdigest()


def test_bundle_is_built_from_the_current_sources(info):
    assert info["source_hash"] == _source_hash(), f"the runtime is stale; {REBUILD}"


def test_every_file_is_there_as_recorded(info):
    assert set(info["files"]) == EXPECTED_FILES
    for name, record in info["files"].items():
        data = (RUNTIME / name).read_bytes()
        assert len(data) == record["bytes"], f"{name} changed size; {REBUILD}"
        assert hashlib.sha256(data).hexdigest() == record["sha256"], f"{name} was changed; {REBUILD}"


def test_the_directory_is_flat_and_its_names_are_valid():
    entries = list(RUNTIME.iterdir())
    assert {entry.name for entry in entries} == EXPECTED_FILES | {"runtime.json"}
    for entry in entries:
        assert entry.is_file() and not entry.is_symlink()
        assert FILE_NAME.match(entry.name)


def test_versions_are_the_pinned_ones(info):
    package = json.loads((SOURCES / "package.json").read_text(encoding="utf-8"))
    assert info["engine"] == package["version"]
    assert info["three"] == package["devDependencies"]["three"]
    assert info["rapier"] == package["devDependencies"]["@dimforge/rapier3d-compat"]
    assert f'"{info["engine"]}"' in _text("engine.js")


def test_template_has_exactly_the_placeholders_the_builder_fills():
    template = _text("index.template.html")
    assert set(re.findall(r"\{\{(.*?)\}\}", template)) == PLACEHOLDERS


def test_template_import_map_and_boot_script():
    template = _text("index.template.html")
    imports = re.search(r'<script type="importmap">(.*?)</script>', template, re.S)
    assert json.loads(imports.group(1)) == {"imports": IMPORT_MAP}
    # Some browsers refuse an import map once a module has begun to load.
    assert template.index('type="importmap"') < template.index("{{MODULEPRELOAD}}")
    assert template.index('type="importmap"') < template.index('<script type="module">')
    assert "import { boot } from 'mixar';\nboot();" in template
    assert '<link rel="icon" href="data:,">' in template
    # Nothing comes from another host, and the policy allows no inline handlers.
    assert not re.search(r'(?:src|href)="(?:https?:)?//', template)
    assert not re.search(r"\son[a-z]+=", template)


def test_engine_imports_only_what_the_page_maps():
    engine = _text("engine.js")
    names = set(re.findall(r'\b(?:import|export)\b[\w$*\s{},]*?(?:\bfrom\s*)?"([^"]+)"', engine))
    names |= set(re.findall(r'\bimport\(\s*"([^"]+)"\s*\)', engine))
    assert names <= set(IMPORT_MAP) - {"mixar"}
    assert "three/webgpu" in names
    # The play host's policy has no 'unsafe-eval'.
    assert not re.search(r"(?<![\w$.])eval\(|\bnew Function\b", engine)


def test_licences_travel_with_the_runtime():
    notices = _text("THIRD-PARTY-NOTICES.txt")
    for text in ("Three.js Authors", "Dimforge", "The Draco Authors", "Apache License", "Permission is hereby granted"):
        assert text.lower() in notices.lower(), text
    assert "LicenseRef-" not in notices  # LICENSES/Apache-2.0.txt has a header of the repository's own
    ported = SOURCES / "third_party"
    if ported.is_dir():
        for path in ported.rglob("LICENSE*"):
            assert path.relative_to(ported).as_posix() in notices, f"{path.name} is not in the notices; {REBUILD}"
    for name in ("three.core.js", "three.webgpu.js", "three.tsl.js", "rapier.js"):
        assert "license" in _text(name)[:400].lower(), name


def test_runtime_unit_tests_pass():
    node, npm = shutil.which("node"), shutil.which("npm")
    if not node or not npm or not (SOURCES / "node_modules").is_dir():
        pytest.skip("needs node and game_runtime/node_modules")
    result = subprocess.run([npm, "test"], cwd=SOURCES, capture_output=True, text=True, timeout=600)
    assert result.returncode == 0, (result.stdout + result.stderr)[-4000:]
