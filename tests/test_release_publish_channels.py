# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later
"""Only the public channels (stable, beta) are announced: a build for any other
channel carries the channel as its version suffix ("4.5.8-acme", because the
backend keeps one release per version across channels) and is registered in
the backend without a public GitHub Release, a Discord post or a fleet
promote."""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOADER = ROOT / ".github/scripts/load_release_manifest.py"


def _load(tmp_path, version, channel, with_mac=False):
    manifest = {
        "schema_version": 1, "status": "pending", "version": version, "tag": f"v{version}",
        "channel": channel, "severity": "recommended", "notify": True,
        "min_supported_version": None, "force_update_below": None,
        "release_notes_md": "Notes", "technical_notes_md": "Tech", "internal_notes_md": "",
        "platforms": {
            "windows": {"s3_key": f"releases/{version}/w.msi", "size": 1, "sha256": "b" * 64},
        },
    }
    if with_mac:
        manifest["platforms"]["mac"] = {"s3_key": f"releases/{version}/m.dmg", "size": 1,
                                        "sha256": "a" * 64}
    mf = tmp_path / "manifest.json"
    mf.write_text(json.dumps(manifest))
    out = tmp_path / "out.txt"
    env = {**os.environ, "VERSION": version, "MANIFEST_FILE": str(mf), "GITHUB_OUTPUT": str(out)}
    res = subprocess.run([sys.executable, "-I", str(LOADER)], env=env,
                         capture_output=True, text=True, cwd=tmp_path)
    outputs = dict(line.split("=", 1) for line in out.read_text().splitlines()
                   if "=" in line) if out.exists() else {}
    return res, outputs


def test_a_public_channel_build_is_public(tmp_path):
    res, outputs = _load(tmp_path, "4.5.8", "stable", with_mac=True)
    assert res.returncode == 0, res.stderr + res.stdout
    assert outputs["public"] == "true"


def test_a_suffixed_build_publishes_to_its_own_channel_privately(tmp_path):
    res, outputs = _load(tmp_path, "4.5.8-acme", "acme")
    assert res.returncode == 0, res.stderr + res.stdout
    assert outputs["channel"] == "acme"
    assert outputs["public"] == "false"
    assert outputs["has_mac"] == "false"


def test_a_suffixed_build_never_goes_to_a_public_channel(tmp_path):
    res, _ = _load(tmp_path, "4.5.8-acme", "stable")
    assert res.returncode != 0


def test_an_unsuffixed_build_needs_a_public_channel(tmp_path):
    res, _ = _load(tmp_path, "4.5.8", "acme")
    assert res.returncode != 0


def test_public_steps_run_only_for_public_channels():
    wf = (ROOT / ".github/workflows/publish-release.yml").read_text()
    gate = "if: steps.mf.outputs.public == 'true'"
    for step in ("id: backend-token", "id: app-token", "id: discord"):
        block = wf.split(step, 1)[1].split("- name:", 1)[0]
        assert gate in block, step
    assert 'RELEASE_URL=""' in wf
    push = (ROOT / "scripts/ci/push_release.py").read_text()
    assert 'choices=["stable", "beta"]' not in push


def test_a_public_release_still_needs_macos(tmp_path):
    # _load stages a Windows-only manifest.
    res, _ = _load(tmp_path, "4.5.8", "stable")
    assert res.returncode != 0
    assert "platforms.mac" in res.stdout + res.stderr


def _push_release():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "push_release_under_test", ROOT / "scripts/ci/push_release.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_push_release_accepts_a_suffixed_version_on_its_own_channel():
    push = _push_release()
    push.require_release_version("4.5.8", "stable")
    push.require_release_version("4.5.8", "beta")
    push.require_release_version("4.5.8-acme", "acme")


def test_push_release_refuses_a_version_that_does_not_match_its_channel():
    import pytest
    push = _push_release()
    for version, channel in (("4.5.8-acme", "stable"), ("4.5.8", "acme"),
                             ("4.5.8-other", "acme"), ("4.5", "stable")):
        with pytest.raises(SystemExit):
            push.require_release_version(version, channel)


def test_publish_summary_does_not_warn_about_a_public_release_for_non_public_channels():
    wf = (ROOT / ".github/workflows/publish-release.yml").read_text()
    summary = wf.split("- name: Publish summary", 1)[1]
    assert summary.index('steps.mf.outputs.public }}" != "true"') < summary.index("::warning::")
