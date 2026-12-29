# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Run against a Mixar executable or .app selected by BUILD."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.fixture
def binary():
    if not os.environ.get("BUILD"):
        pytest.skip("Set BUILD to the Mixar executable or .app")
    path = Path(os.environ["BUILD"]).expanduser().resolve()
    return path / "Contents/MacOS/Mixar" if path.suffix == ".app" else path


@pytest.mark.parametrize("script,mode", [
    ("differential", "1"), ("camera", "1"), ("staged", "1"), ("undo", "0"), ("undo", "1"),
])
def test_inspection_binary(binary, script, mode, tmp_path):
    path = Path(__file__).resolve().parent / "inspection" / (script + ".py")
    env = dict(os.environ, MIXAR_PER_TAB_UNDO=mode, BLENDER_USER_CONFIG=str(tmp_path))
    run = subprocess.run([str(binary), "--background", "--factory-startup", "--disable-autoexec",
                          "--python-exit-code", "1", "--python", str(path)],
                         env=env, cwd=tmp_path, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, timeout=180)
    assert run.returncode == 0 and "INSPECTION PASS" in run.stdout, run.stdout[-4000:]


def _gui(binary, visibility, tmp_path):
    """Use a fresh GUI process per case so a native crash cannot hide the other result."""
    from qa.large_scene import run

    script = Path(__file__).resolve().parent / "inspection" / "render_job.py"
    cmd = [str(binary), *run.flags(), "--enable-event-simulate", "--python", str(script),
           "--", visibility]
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        cmd = ["xvfb-run", "-a", "-s", "-screen 0 1440x900x24", *cmd]
    log = tmp_path / "app.log"
    try:
        run.launch(tmp_path, "mixar", cmd, timeout=300)
    except (RuntimeError, subprocess.TimeoutExpired):
        if log.exists():
            print(log.read_text(errors="replace")[-4000:])
        raise
    output = log.read_text(errors="replace")
    if "INSPECTION PASS" not in output:
        tags = [line for line in output.splitlines()
                if 'id=SCScene' in line or 'DEG_relations_tag_update:' in line]
        pytest.fail('\n'.join(tags[-15:]) + '\n' + output[-4000:])
    return output


def _compare_edits(control, inspected):
    def read(root):
        return json.loads((root / "edit.json").read_text(encoding="utf8"))

    expected, actual = read(control), read(inspected)
    # Keep the stage and callback boundaries. An identical set at teardown
    # cannot substitute for updates at either link.
    assert expected and [p[:3] for p in actual] == [p[:3] for p in expected]
    for baseline, observed in zip(expected, actual):
        if baseline[3] != observed[3]:
            before = set(map(tuple, baseline[3]))
            after = set(map(tuple, observed[3]))
            pytest.fail(f"{baseline[:3]} expected {len(baseline[3])}, got {len(observed[3])}, "
                        f"extra {sorted(after - before)[:10]}, missing {sorted(before - after)[:10]}")


@pytest.mark.parametrize("visibility", [
    "shown", "unshown", "shown_locked", "unshown_unlocked", "edit", "edit_idle",
])
def test_masked_render_job(binary, visibility, tmp_path):
    from PIL import Image

    control = tmp_path / "control"
    if visibility.startswith("edit"):
        _gui(binary, visibility + "_control", control)
    _gui(binary, visibility, tmp_path)
    if visibility.startswith("edit"):
        _compare_edits(control, tmp_path)
    with Image.open(tmp_path / "inspection.png") as image:
        assert image.size == (128, 96)
        # The red object sits directly above the green subject in the top view.
        red, green, blue = image.convert("RGB").getpixel((64, 48))
        assert green > max(red, blue) + 30, (red, green, blue)


@pytest.mark.parametrize("phase", ["preparing", "rendering", "projection"])
def test_quit_inspection(binary, phase, tmp_path):
    output = _gui(binary, "quit_" + phase, tmp_path)
    assert "INSPECTION EXIT DURING " + phase in output, output[-4000:]
    assert "INSPECTION POOL JOINED" in output, output[-4000:]
    if phase == "rendering":
        assert "INSPECTION RENDER TERMINATED" in output, output[-4000:]
