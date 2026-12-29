# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Startup walks, registration order and optional Windows cache preparation."""

from importlib.util import cache_from_source
import os
from pathlib import Path
import sys
from threading import Event

import pytest

from mixar import startup_cache, startup_discovery


@pytest.fixture
def tree(tmp_path):
    root = tmp_path / 'modules'
    for rel in ('real/__init__.py', 'sibling.py', 'sibling/content.py', 'ui/ops.py',
                'ui/__init__.py', 'ui/keymap.py', 'ui/properties/settings.py',
                'ui/panels/card.py', '__cache/ui/ops.py', '.old/ui/ops.py',
                'a/b/c/d/e/f/ui/deep.py', 'a/ui/__hidden.py', 'a/ui/.temp/tool.py'):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    yield root
    for name in list(sys.modules):
        if name == 'qa_packages' or name.startswith('qa_packages.'):
            del sys.modules[name]


def test_one_scan_handles_packages_and_deep_ui_in_registration_order(tree, monkeypatch):
    scanned = set()
    original = os.scandir

    def counted(directory):
        assert Path(directory) not in scanned
        scanned.add(Path(directory))
        return original(directory)

    monkeypatch.setattr(os, 'scandir', counted)
    files = startup_discovery.discover(tree, 'qa_packages', max_depth=6)
    assert [p.name for p in files] == ['settings.py', 'ops.py', 'deep.py', 'keymap.py', 'card.py']
    assert tree / '.old' not in scanned and tree / '__cache' not in scanned
    assert sys.modules['qa_packages.a.b.c.d.e'].__path__ == [str(tree / 'a/b/c/d/e')]
    for skip in ('real', 'sibling', 'a.b.c.d.e.f', 'ui'):
        assert 'qa_packages.' + skip not in sys.modules


def test_reload_keeps_existing_package_and_reflects_changes(tree, monkeypatch):
    original = object()
    monkeypatch.setitem(sys.modules, 'qa_packages.a', original)
    first = startup_discovery.discover(tree, 'qa_packages')
    first[0].unlink()
    second = startup_discovery.discover(tree, 'qa_packages')
    assert second == first[1:]
    assert sys.modules['qa_packages.a'] is original


def test_unreadable_branch_does_not_suppress_its_siblings(tree, monkeypatch):
    original = os.scandir

    def unreadable(directory):
        if Path(directory).name == 'a':
            raise PermissionError
        return original(directory)

    monkeypatch.setattr(os, 'scandir', unreadable)
    assert [p.name for p in startup_discovery.discover(tree)] == [
        'settings.py', 'ops.py', 'keymap.py', 'card.py']


def test_cache_is_external_never_executes_and_skips_warm_launch(tree, monkeypatch):
    monkeypatch.setattr(sys, 'pycache_prefix', str(tree.parent / 'bytecode'))
    monkeypatch.setattr(sys, 'dont_write_bytecode', False)
    files = startup_discovery.discover(tree)
    for path in files:
        path.write_text("raise RuntimeError('must never run on the worker')\n")
    startup_cache._prepare(files, tree, Event(), lambda: 0)
    assert all(Path(cache_from_source(str(path))).is_file() for path in files)
    assert not list(tree.rglob('*.pyc'))
    monkeypatch.setattr(startup_cache, '_warm', lambda *args: pytest.fail('warm cache reread'))
    startup_cache._prepare(files, tree, Event(), lambda: 0)


@pytest.mark.parametrize('platform, prefix, disabled', [
    ('linux', '/cache', False), ('darwin', '/cache', False),
    ('win32', None, False), ('win32', '/cache', True),
])
def test_only_windows_with_writable_external_cache_queues_work(tree, monkeypatch, platform, prefix, disabled):
    monkeypatch.setattr(sys, 'platform', platform)
    monkeypatch.setattr(sys, 'pycache_prefix', prefix)
    monkeypatch.setattr(sys, 'dont_write_bytecode', disabled)
    assert startup_cache.prepare([tree / 'ui/ops.py'], tree, lambda: 0) is None


def test_worker_skips_processed_files_and_stops_on_reload(tree, monkeypatch):
    files = startup_discovery.discover(tree)
    seen = []
    stop = Event()

    def warm(path, root):
        seen.append(path)
        stop.set()

    monkeypatch.setattr(startup_cache, '_warm', warm)
    startup_cache._prepare(files, tree, stop, lambda: 2)
    assert seen == [files[2]]


def test_failed_compile_does_not_stop_later_files(tree, monkeypatch):
    monkeypatch.setattr(sys, 'pycache_prefix', str(tree.parent / 'bytecode'))
    monkeypatch.setattr(sys, 'dont_write_bytecode', False)
    files = startup_discovery.discover(tree)
    files[0].write_text('invalid python!')
    startup_cache._prepare(files, tree, Event(), lambda: 0)
    assert not Path(cache_from_source(str(files[0]))).exists()
    assert Path(cache_from_source(str(files[-1]))).is_file()


def test_splash_check_never_loads_the_tour_but_observes_a_running_one(monkeypatch):
    from types import SimpleNamespace
    from mixar.modules.common.utils.tour import tour_running

    name = 'mixar.modules.onboarding.core.tour.session'
    monkeypatch.delitem(sys.modules, name, raising=False)
    assert not tour_running()
    assert name not in sys.modules
    monkeypatch.setitem(sys.modules, name, SimpleNamespace())
    assert not tour_running()
    monkeypatch.setitem(sys.modules, name, SimpleNamespace(is_running=lambda: True))
    assert tour_running()


def test_available_runtime_skips_archive_import(monkeypatch, tmp_path):
    import builtins
    from importlib.util import module_from_spec, spec_from_file_location
    from mixar.modules.local_models.core import runtime as original

    original_import = builtins.__import__

    def observe(name, *args, **kwargs):
        if name == 'archive':
            pytest.fail('archive imported for installed runtime')
        return original_import(name, *args, **kwargs)

    spec = spec_from_file_location(original.__package__ + '._qa_runtime', original.__file__)
    runtime = module_from_spec(spec)
    monkeypatch.setattr(builtins, '__import__', observe)
    spec.loader.exec_module(runtime)
    installed = str(tmp_path / 'llama-server.exe')
    monkeypatch.setattr(runtime, 'runtime_candidates', lambda **kw: [dict(variant='cpu', asset='setup.zip')])
    monkeypatch.setattr(runtime, 'server_binary_path', lambda variant: installed)
    monkeypatch.setattr(runtime.manifest, 'set_runtime', lambda *args: None)
    assert runtime.ensure_runtime() == installed
