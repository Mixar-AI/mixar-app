# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
import itertools
import os
import pytest
from .support import App


def numbers(name, default):
    return [int(x) for x in os.environ.get(name, default).split(',')]


def pytest_generate_tests(metafunc):
    if {'workers', 'seed', 'mode'} <= set(metafunc.fixturenames):
        counts = numbers('MIXAR_ACCEPTANCE_WORKERS', '1,4,16')
        seeds = numbers('MIXAR_ACCEPTANCE_SEEDS', '7')
        assert counts and all(1 <= n <= 64 for n in counts)
        assert seeds and len(set(counts)) == len(counts) and len(set(seeds)) == len(seeds)
        metafunc.parametrize('workers,seed,mode', list(itertools.product(counts, seeds, ('gil', 'nogil'))))


@pytest.fixture
def real_app(tmp_path):
    binary = os.environ.get('MIXAR_TEST_PARALLEL_APP')
    if not binary:
        pytest.skip('Requires MIXAR_TEST_PARALLEL_APP; no bpy-stub fallback')
    return App(binary, tmp_path)
