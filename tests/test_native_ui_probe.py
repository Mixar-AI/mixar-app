# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Optional UI probes may skip only when the host lacks a compiler."""

import subprocess

import pytest

import native_ui_probe as probe


def test_unavailable_toolchain_preserves_each_probe_policy(tmp_path, monkeypatch):
    monkeypatch.setattr(probe, '_msvc_paths', lambda: {})
    monkeypatch.setattr(probe.shutil, 'which', lambda *args, **kwargs: None)
    with pytest.raises(pytest.skip.Exception, match='compiler unavailable'):
        probe.compile_ui_probe(tmp_path / 'optional', [], [], required=False)
    with pytest.raises(RuntimeError, match='Install a C'):
        probe.compile_ui_probe(tmp_path / 'required', [], [])


def test_optional_probe_cannot_hide_a_build_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(probe.shutil, 'which', lambda *_args, **_kwargs: 'c++')

    def failed(command, **kwargs):
        assert kwargs['check'] and kwargs['cwd'] == tmp_path
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(probe.subprocess, 'run', failed)
    with pytest.raises(subprocess.CalledProcessError):
        probe.compile_ui_probe(tmp_path / 'broken', [tmp_path / 'broken.cc'], [], required=False)
