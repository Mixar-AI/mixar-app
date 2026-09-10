# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Main-run checks for the opt-in GUI runtime. No model/provider requests."""
FOREIGN = '''
import threading
failures = []
foreign_errors = []
def foreign_access():
    callback = lambda: None
    actions = (
        ('RNA', lambda: bpy.data.objects),
        ('context', lambda: bpy.context.scene),
        ('timer register', lambda: bpy.app.timers.register(callback)),
        ('timer query', lambda: bpy.app.timers.is_registered(callback)),
        ('timer unregister', lambda: bpy.app.timers.unregister(callback)),
    )
    for name, action in actions:
        try:
            action()
        except RuntimeError as exc:
            foreign_errors.append((name, str(exc)))
        except Exception as exc:
            failures.append((name, type(exc).__name__, str(exc)))
        else:
            failures.append((name, 'unguarded'))
thread = threading.Thread(target=foreign_access)
thread.start()
thread.join(5)
assert not thread.is_alive() and not failures, failures
assert len(foreign_errors) == 5, foreign_errors
result = {'rejected': foreign_errors}
'''

HANDLERS = '''
import threading
handlers = bpy.app.handlers.frame_change_pre
observed = []
def first(scene):
    observed.append('first')
    handlers.remove(first)
    handlers.append(late)
def second(scene, graph):
    observed.append('second')
def late(scene):
    observed.append('late')
try:
    handlers.extend((first, second))
    bpy.context.scene.frame_set(11)
    assert observed == ['first', 'second'], observed
    observed.clear()
    bpy.context.scene.frame_set(12)
    assert observed == ['second', 'late'], observed
finally:
    handlers[:] = [fn for fn in handlers if fn is not first and fn is not second and fn is not late]

persistent_calls = []
@bpy.app.handlers.persistent
def persistent(scene):
    persistent_calls.append(scene.frame_current)
def temporary(scene):
    pass
class UnhashableCallback:
    __hash__ = None
    def __call__(self, scene, graph):
        pass
unhashable = UnhashableCallback()
def noise(scene):
    pass
stopping = threading.Event()
started = threading.Event()
mutations = [0]
errors = []
def mutate_handlers():
    try:
        while not stopping.is_set():
            handlers.append(noise)
            try:
                handlers.remove(noise)
            except ValueError:
                pass # Main reset can remove the same nonpersistent callback.
            mutations[0] += 1
            started.set()
    except BaseException as exc:
        errors.append(str(exc))
        started.set()
thread = threading.Thread(target=mutate_handlers)
try:
    handlers.extend((persistent, temporary, unhashable))
    thread.start()
    assert started.wait(5)
    for frame in range(13, 33):
        bpy.context.scene.frame_set(frame)
    bpy.ops.wm.open_mainfile(filepath=source_blend, use_scripts=False, load_ui=False)
    assert persistent in handlers
    assert temporary not in handlers and unhashable not in handlers
    bpy.context.scene.frame_set(33)
    assert persistent_calls and persistent_calls[-1] == 33
finally:
    stopping.set()
    thread.join(5)
    assert not thread.is_alive()
    handlers[:] = [fn for fn in handlers if fn is not noise and fn is not persistent and fn is not temporary and fn is not unhashable]
assert mutations[0] and not errors, errors
result = {'snapshot_self_removal': True, 'persistent_kept': True,
          'nonpersistent_removed': True, 'unhashable_callable_removed': True,
          'concurrent_list_mutations': mutations[0], 'callbacks_observed': len(persistent_calls)}
'''

FORWARDED = """
import threading
from mixar.modules.common.utils.main_thread_callbacks import submit
key = '_parallel_main_callback_proof'
bpy.context.window_manager[key] = 0
def apply_result():
    assert threading.current_thread() is threading.main_thread()
    wm = bpy.context.window_manager
    wm[key] = wm[key] + 1
def producer():
    for index in range(10):
        submit(apply_result)
thread = threading.Thread(target=producer)
thread.start()
thread.join(5)
assert not thread.is_alive()
result = True
"""
