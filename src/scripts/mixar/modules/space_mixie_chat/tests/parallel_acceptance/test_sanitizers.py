# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Instrument real native ownership components, explicitly NOT the full Blender app."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import pytest
from .support import HERE, owned_run

SUBJECTS = [
    ('mixar_task_access_test.cc','mixar_task_access_lifecycle_test.cc','mixar_task_access_concurrency_test.cc'),
    ('mixar_lifetime_access_test.cc',),
    ('mixar_native_access_test.cc',),
    ('mixar_node_lifetime_test.cc',),
]


@pytest.mark.parametrize('sanitizer',['address,undefined','thread'])
@pytest.mark.parametrize('sources',SUBJECTS,ids=['access','retirement','handles','nodes'])
def test_instrumented_native_ownership(tmp_path,sanitizer,sources):
    if os.environ.get('MIXAR_ACCEPTANCE_SANITIZERS')!='1':
        pytest.skip('Opt in to native sanitizer builds with MIXAR_ACCEPTANCE_SANITIZERS=1')
    native=HERE.parents[6]/'src/source/blender/blenlib'
    if sys.platform=='darwin':
        sdk=subprocess.check_output(['xcrun','--sdk','macosx','--show-sdk-path'],text=True).strip()
        compiler=['xcrun','--sdk','macosx','clang++','-isysroot',sdk]
    else:
        compiler=[shutil.which('clang++') or 'clang++']
    output=tmp_path/'native-test'
    command=[*compiler,'-std=c++17','-pthread','-O1','-g','-Wall','-Wextra','-Werror',
             '-fno-omit-frame-pointer',f'-fsanitize={sanitizer}','-I',str(native),
             *(str(native/'tests'/name) for name in sources),'-o',str(output)]
    owned_run(command,tmp_path/'compile',timeout=120)
    env=dict(os.environ,ASAN_OPTIONS='halt_on_error=1',UBSAN_OPTIONS='halt_on_error=1',TSAN_OPTIONS='halt_on_error=1')
    owned_run([str(output)],tmp_path/'execute',env=env,timeout=90)
