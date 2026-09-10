# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Programs exercising stop interception, independently of execution transport."""

UNSUPPORTED = {
    name: f"try:\n    while True:\n        value = 1\nexcept {kind}:\n    while True:\n        value = 2"
    for name, kind in [('specific_deadline', 'TimeoutError'), ('specific_cancel', 'InterruptedError'),
                       ('broad_exception', 'Exception'), ('base_exception', 'BaseException'),
                       ('bare_except', '')]
}
UNSUPPORTED.update({
    'repeated_catches': "while True:\n    try:\n        value = 1\n    except Exception:\n        pass",
    'nested_catch': "def inner():\n    try:\n        while True:\n            value = 1\n    except InterruptedError:\n        inner()\ninner()",
    'looping_finally': "try:\n    while True:\n        value = 1\nfinally:\n    while True:\n        value = 2",
    'nested_finally_call': "def cleanup():\n    while True:\n        value = 1\ntry:\n    while True:\n        value = 2\nfinally:\n    cleanup()",
    'finally_return': "def inner():\n    try:\n        while True:\n            value = 1\n    finally:\n        return\nwhile True:\n    inner()",
    'alias_catch': "caught = Exception\ntry:\n    while True:\n        value = 1\nexcept caught:\n    while True:\n        value = 2",
    'rebound_leaf': "ValueError = Exception\ntry:\n    while True:\n        value = 1\nexcept ValueError:\n    while True:\n        value = 2",
    'parameter_leaf': "def inner(RuntimeError):\n    try:\n        while True:\n            value = 1\n    except RuntimeError:\n        while True:\n            value = 2\ninner(Exception)",
    'rebound_cleanup_print': "def print(x):\n    while True:\n        value = 1\ntry:\n    value = 2\nfinally:\n    print('cleanup')",
})

BOUNDED = {
    'plain': "try:\n    START\n    while True:\n        generator = (value for value in range(2))\n        next(generator); generator = None\nfinally:\n    print('cleanup-plain')",
    'nested': "def inner():\n    try:\n        START\n        while True:\n            value = 1 + 1\n    finally:\n        print('cleanup-inner')\ntry:\n    inner()\nfinally:\n    print('cleanup-outer')",
    'repeated_safe_catches': "try:\n    START\n    while True:\n        try:\n            raise ValueError('ordinary')\n        except (ValueError, TypeError):\n            value = 1\nfinally:\n    print('cleanup-repeated')",
}
CLEANUP = {'plain':['cleanup-plain'], 'nested':['cleanup-inner','cleanup-outer'],
           'repeated_safe_catches':['cleanup-repeated']}


def stopped_cleanup(name, stdout):
    """Stops permit an ordered subset; never silently call it complete cleanup."""
    expected, observed = CLEANUP[name], stdout.splitlines()
    remaining = iter(expected)
    assert all(any(candidate == line for candidate in remaining) for line in observed), observed
    return {'expected': expected, 'observed': observed, 'complete': observed == expected}


def normal_scripts():
    return [{'filename': name+'.py', 'source': source.replace('START', 'value = 0').replace(
        'while True:', 'for iteration in range(2):')+'\n__result__ = 42'}
        for name, source in BOUNDED.items()]
