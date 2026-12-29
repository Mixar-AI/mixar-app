# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The build folder, made from a stand-in runtime."""

import hashlib
import json
import os
import re
import time
import zipfile

import pytest

from mixar.modules.game_engine import constants
from mixar.modules.game_engine.core import bundle, workspace
from mixar.modules.game_engine.core.params import GameError

TEMPLATE = ("<title>{{TITLE}}</title><meta content=\"{{ENGINE_VERSION}}\"><style>:root{--b:{{THEME_BACKGROUND}};"
            "--a:{{THEME_ACCENT}}}</style>{{MODULEPRELOAD}}<h1>{{TITLE}}</h1>")


def make_runtime(folder, template=TEMPLATE, drop=(), extra=()):
    os.makedirs(folder, exist_ok=True)
    files = {}
    for name in [*constants.REQUIRED_RUNTIME_FILES, "draco_decoder.wasm", *extra]:
        body = (template if name == constants.TEMPLATE_FILE else f"/* {name} */").encode()
        (folder / name).write_bytes(body)
        files[name] = {"bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}
    (folder / "runtime.json").write_text(json.dumps({"engine": "0.4.2", "files": files}))
    for name in drop:
        (folder / name).unlink()
    return str(folder)


def assemble(tmp_path, scripts=None, title="Canyon Run", theme=None, runtime=None):
    runtime = runtime or make_runtime(tmp_path / "runtime")
    folder = tmp_path / "out"
    folder.mkdir()
    (folder / "scene.glb").write_bytes(b"glTF....")
    manifest = {"title": title, "theme": theme or {}, "entities": []}
    return folder, bundle.assemble(str(folder), runtime, bundle.load_runtime(runtime), manifest, scripts or {})


def test_the_folder_is_flat_complete_and_hashed(tmp_path):
    folder, files = assemble(tmp_path, {"door": "export default 1;\r\n"})
    names = [name for name, _size, _sha in files]
    assert names == sorted(os.listdir(folder)) and "index.template.html" not in names and "runtime.json" not in names
    assert {"index.html", "game.json", "scene.glb", "engine.js", "draco_decoder.wasm", "script_door.js"} <= set(names)
    for name, size, sha in files:
        body = (folder / name).read_bytes()
        assert (len(body), hashlib.sha256(body).hexdigest()) == (size, sha), name
        assert re.match(constants.FILE_NAME_PATTERN, name)
    assert json.loads((folder / "game.json").read_text())["title"] == "Canyon Run"


def test_a_hostile_title_stays_text(tmp_path):
    folder, _ = assemble(tmp_path, {"b": "x", "a": "y"}, title="</title><script>alert(1)</script>{{THEME_ACCENT}}\"",
                         theme={"accent": "red;}</style><script>", "background": "#123456"})
    page = (folder / "index.html").read_text()
    assert "<script>" not in page and "&lt;/title&gt;&lt;script&gt;" in page
    assert "{{THEME_ACCENT}}&quot;" in page  # typed by the user: text, not a placeholder
    assert "--b:#123456;--a:#7F9B78" in page and "0.4.2" in page
    assert page.count('<link rel="modulepreload" href="./script_') == 2


def test_every_placeholder_of_the_real_template_is_known():
    path = os.path.join(bundle.runtime_directory(), constants.TEMPLATE_FILE)
    if not os.path.isfile(path):
        pytest.skip("the runtime is not built")
    with open(path, encoding="utf-8") as handle:
        page = bundle.render_index(handle.read(), title="T", theme={}, scripts=[], engine="1")
    assert "{{" not in page and '"mixar": "./engine.js"' in page


def test_a_template_from_another_version_is_refused(tmp_path):
    with pytest.raises(GameError, match="template"):
        assemble(tmp_path, runtime=make_runtime(tmp_path / "r", TEMPLATE + "{{NEW_THING}}"))


@pytest.mark.parametrize("break_it", ["none", "no_index", "missing", "short", "not_listed", "garbage"])
def test_a_broken_runtime_is_one_clear_message(tmp_path, break_it):
    runtime = tmp_path / "runtime"
    if break_it != "none":
        make_runtime(runtime, drop=["rapier.js"] if break_it == "missing" else ["runtime.json"] if break_it == "no_index" else ())
    if break_it == "short":
        (runtime / "engine.js").write_text("")
    if break_it == "garbage":
        (runtime / "runtime.json").write_text("[1]")
    if break_it == "not_listed":
        (runtime / "runtime.json").write_text('{"files": {}}')
    with pytest.raises(GameError) as error:
        bundle.load_runtime(str(runtime))
    assert "reinstall or update" in str(error.value) and str(tmp_path) not in str(error.value)


def test_limits(tmp_path, monkeypatch):
    with pytest.raises(GameError, match="limit is 64"):
        assemble(tmp_path, {f"s{i}": "x" for i in range(70)})
    folder = tmp_path / "out"
    for name in os.listdir(folder):
        os.remove(folder / name)
    (folder / "bad name.txt").write_text("x")
    with pytest.raises(GameError, match="bad name"):
        bundle.check_folder(str(folder), {})
    os.remove(folder / "bad name.txt")
    (folder / "scene.glb").write_bytes(b"x" * 2_000_000)
    monkeypatch.setattr(bundle, "MAX_BUILD_BYTES", 1_000_000)
    with pytest.raises(GameError, match="2 MB; the limit is 1 MB.*scene.glb"):
        bundle.check_folder(str(folder), {})


def test_the_zip_unpacks_to_the_folder(tmp_path):
    folder, files = assemble(tmp_path)
    target = tmp_path / "game.zip"
    bundle.write_zip(str(folder), files, str(target))
    with zipfile.ZipFile(target) as archive:
        assert archive.testzip() is None and archive.namelist() == [name for name, _s, _h in files]
    assert not (tmp_path / "game.zip.part").exists()
    with pytest.raises(OSError):
        bundle.write_zip(str(folder), [("absent.js", 1, "")], str(tmp_path / "bad.zip"))
    assert not (tmp_path / "bad.zip").exists() and not (tmp_path / "bad.zip.part").exists()


def test_builds_are_committed_and_pruned(tmp_path):
    workspace.set_base_dir(str(tmp_path))
    try:
        made = []
        for index in range(8):
            build_id, staging = workspace.make_staging()
            assert os.path.basename(workspace.commit(build_id, staging)) == build_id
            old = time.time() - 100_000 + index
            os.utime(tmp_path / build_id, (old, old))
            made.append(build_id)
        _id, abandoned = workspace.make_staging()
        os.utime(abandoned, (1, 1))
        (tmp_path / "my own folder").mkdir()
        os.utime(tmp_path / "my own folder", (1, 1))
        young_id, young = workspace.make_staging()
        workspace.commit(young_id, young)
        workspace.prune({made[0]})
        left = set(os.listdir(tmp_path))
        assert left == {made[0], *made[-3:], young_id, "my own folder"}
    finally:
        workspace.set_base_dir(None)


def test_the_world_note_is_reworded_for_a_game():
    from mixar.modules.game_engine.core import game_glb
    from mixar.modules.space_mixie_chat.core.export_web import WORLD_NOTE

    assert game_glb._for_a_game(None) == []
    assert game_glb._for_a_game("2 area light(s) were left out.") == ["2 area light(s) were left out."]
    both = game_glb._for_a_game("2 area light(s) were left out. " + WORLD_NOTE)
    assert both == ["2 area light(s) were left out.", game_glb.WORLD_NOTE]
    assert "three.js" not in " ".join(both)
