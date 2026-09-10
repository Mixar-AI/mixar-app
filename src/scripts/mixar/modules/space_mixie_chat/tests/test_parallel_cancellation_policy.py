# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
import pytest
from test_parallel_source_policy import policy
from parallel_cancellation_cases import UNSUPPORTED, BOUNDED


@pytest.mark.parametrize('name', UNSUPPORTED)
def test_unbounded_stop_control_is_structured_prelaunch_refusal(name, monkeypatch):
    calls = []
    monkeypatch.setattr(policy, 'worker_builtins', lambda: calls.append(True))
    with pytest.raises(policy.SourceAdmissionError) as error:
        policy.prepare_batch([{'source': "print('must not launch')"},
                              {'source': UNSUPPORTED[name], 'filename': name+'.py'}])
    assert error.value.code == 'unsupported_cancellation_control'
    assert error.value.filename == name+'.py' and error.value.line > 0
    assert not calls


@pytest.mark.parametrize('source', list(BOUNDED.values()))
def test_bounded_cleanup_and_safe_handlers_remain_admitted(source):
    policy.validate_source(source.replace('START', 'value = 0'), 'bounded.py')


@pytest.mark.parametrize('binding', [
    'for ValueError in []: pass', 'def ValueError(): pass', 'import math as RuntimeError',
    'from math import sin as TypeError', 'x = [1 for IndexError in []]',
    'try: value=1\nexcept ReferenceError as ValueError: pass',
    'x = lambda AssertionError: 1',
])
def test_every_binding_form_protects_exception_identity(binding):
    with pytest.raises(policy.SourceAdmissionError):
        policy.validate_source(binding, 'binding.py')


def test_cleanup_budget_and_dynamic_operations_refused():
    for cleanup in ['obj.x = 1', 'x += 1', 'x = function()', 'raise ValueError()',
                    "print('x', end='')", 'x = [1]', 'if True: pass', 'print(1)',
                    "print('"+'x'*1025+"')", '\n'.join('pass' for _ in range(129))]:
        source = 'try:\n    value = 1\nfinally:\n'+'\n'.join('    '+line for line in cleanup.splitlines())
        with pytest.raises(policy.SourceAdmissionError):
            policy.validate_source(source, 'cleanup.py')
