# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""`WM_msgbus_handle` must survive callbacks that remove or add subscribers.

mixar-backend#2132: on macOS the app died in `WM_msgbus_handle`
(wm_message_bus.cc:128, reading the `tag` of a subscriber) called from
`wm_event_do_notifiers`. Upstream's loop keeps using the subscriber it has just
notified: it clears its tag and follows its `next`. A callback that removed
that subscriber (`bpy.msgbus.clear_by_owner` on its own owner, a file load that
destroys the bus) left the loop on freed memory.

The first fix scanned again from the start after every removal. A callback that
cleared its owner, subscribed again and wrote the property it watches was then
notified for ever inside one call and the app froze, or, when the allocator
handed the freed block to the new subscriber, one before it ran twice.

The next version went through the subscribers once. A subscriber notified before
a later callback wrote stays tagged, and a write did not count one that was
tagged already: alone on the bus it was never notified again. That rule is
upstream's.

The native fixture supplies the list, allocator and set around the real
wm_message_bus.cc, which is compiled whole without its includes. Its
`MEM_delete` poisons instead of freeing, so a loop that uses a removed
subscriber fails on every platform. Every case runs with an allocator that never
hands a freed block out again and with one that does so at once.
"""

from pathlib import Path
import os
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
MSGBUS = ROOT / 'src/source/blender/windowmanager/message_bus/intern/wm_message_bus.cc'
FIXTURE = ROOT / 'tests/native/msgbus_dispatch_removal.cc'

SCENARIOS = (
    'plain',
    'remove_self', 'remove_self_last_of_key', 'remove_other', 'remove_id', 'replace_other',
    'rearm', 'write_own_property', 'rearm_and_write', 'rearm_and_write_alone',
    'two_rearm_and_write', 'remove_self_and_write', 'clear_tagged',
    'move_and_write', 'rearm_then_written_by_other',
    'destroy', 'nested', 'nested_destroy',
)


def program(source):
    body = '\n'.join(line for line in source.splitlines() if not line.startswith('#include'))
    return FIXTURE.read_text(encoding='utf-8').replace('// PRODUCTION_FILE', body)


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


@pytest.mark.parametrize('allocator', ('strict', 'reuse'))
@pytest.mark.parametrize('scenario', SCENARIOS)
def test_dispatch_survives_what_a_callback_does(dispatch_binary, scenario, allocator):
    completed = subprocess.run([str(dispatch_binary), scenario, allocator],
                               capture_output=True, text=True, timeout=60)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert completed.stdout.strip() == f'PASS {scenario} {allocator}'
