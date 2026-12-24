# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""`WM_msgbus_handle` must survive a subscriber that removes subscribers.

mixar-backend#2132: on macOS the app died in `WM_msgbus_handle`
(wm_message_bus.cc:128, reading the `tag` of a subscriber) called from
`wm_event_do_notifiers`. Upstream's loop keeps using the subscriber it has just
notified: it clears its tag and follows its `next`. A callback that removed
that subscriber (`bpy.msgbus.clear_by_owner` on its own owner, a file load that
destroys the bus) left the loop on freed memory.

The native fixture supplies the list, allocator and set around the real
functions, which are extracted from the overlay's wm_message_bus.cc. Its
`MEM_delete` poisons instead of freeing, so the upstream loop fails every
removal case on every platform.
"""

from pathlib import Path
import os
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
MSGBUS = ROOT / 'src/source/blender/windowmanager/message_bus/intern/wm_message_bus.cc'
FIXTURE = ROOT / 'tests/native/msgbus_dispatch_removal.cc'

FUNCTIONS = (
    'void WM_msgbus_destroy(wmMsgBus *mbus)',
    'void WM_msgbus_clear_by_owner(wmMsgBus *mbus, void *owner)',
    'static bool wm_msgbus_has_value(',
    'void WM_msgbus_handle(wmMsgBus *mbus, bContext *C)',
)
SCENARIOS = ('plain', 'remove_self', 'remove_self_last_of_key', 'rearm', 'remove_other', 'destroy')


def _definition(source, signature):
    start = source.index(signature)
    return source[start:source.index('\n}\n', start) + 3]


def program(source):
    counters = [line for line in source.splitlines() if line.startswith('static uint64_t g_')]
    definitions = counters + [_definition(source, signature) for signature in FUNCTIONS
                              if signature in source]
    return FIXTURE.read_text(encoding='utf-8').replace(
        '// PRODUCTION_FUNCTIONS', '\n\n'.join(definitions))


def build(folder, source):
    compiler = (shutil.which('cl') if os.name == 'nt' else None)
    compiler = compiler or shutil.which('clang++') or shutil.which('g++')
    if compiler is None:
        pytest.skip('C++ compiler required (on Windows, use a VS developer shell)')
    cc = folder / 'msgbus_dispatch.cc'
    cc.write_text(program(source), encoding='utf-8')
    binary = folder / ('msgbus_dispatch.exe' if os.name == 'nt' else 'msgbus_dispatch')
    if Path(compiler).stem.lower() == 'cl':
        command = [compiler, '/nologo', '/EHsc', '/std:c++20', '/utf-8', str(cc), '/Fe:' + str(binary)]
    else:
        command = [compiler, '-std=c++20', str(cc), '-o', str(binary)]
    completed = subprocess.run(command, cwd=folder, capture_output=True, text=True)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    return binary


@pytest.fixture(scope='module')
def dispatch_binary(tmp_path_factory):
    return build(tmp_path_factory.mktemp('msgbus-dispatch'), MSGBUS.read_text(encoding='utf-8'))


def test_every_removal_is_counted():
    source = MSGBUS.read_text(encoding='utf-8')
    # Each place that frees a subscriber or the bus tells the dispatch loop.
    assert source.count('MEM_delete(msg_lnk);\n') == source.count('g_subscriber_removals++;') == 2
    assert _definition(source, FUNCTIONS[0]).index('g_msgbus_destroys++;') < _definition(
        source, FUNCTIONS[0]).index('MEM_delete(mbus);')


@pytest.mark.parametrize('scenario', SCENARIOS)
def test_dispatch_survives_removal_from_a_callback(dispatch_binary, scenario):
    completed = subprocess.run([str(dispatch_binary), scenario], capture_output=True, text=True)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert completed.stdout.strip() == f'PASS {scenario}'
