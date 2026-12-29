# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Hold a real worker until WM enters exit_pre. No Blender access on the worker."""
import threading

import bpy


class QuitProbe:
    def __init__(self, preview, phase):
        self.phase = phase
        self.preview = preview
        self.entered = threading.Event()
        self.release = threading.Event()
        self.resumed = threading.Event()
        self.main = threading.get_ident()
        capture = preview.inspection_job.inspection_capture
        if phase == 'rendering':
            bpy.app.handlers.frame_change_pre.append(self.wait)
            bpy.app.handlers.render_cancel.append(self.terminal)
            bpy.app.handlers.render_complete.append(self.terminal)
        else:
            owner, name = ((capture, '_index') if phase == 'preparing'
                           else (capture.Geometry, 'project'))
            function = getattr(owner, name)

            def gated(*args):
                self.wait()
                return function(*args)

            setattr(owner, name, gated)

    def wait(self, *_):
        if threading.get_ident() != self.main and not self.entered.is_set():
            self.entered.set()
            if self.release.wait(timeout=60):
                self.resumed.set()

    def terminal(self, *_):
        if self.resumed.is_set():
            print('INSPECTION RENDER TERMINATED', flush=True)

    def arm(self):
        handlers = bpy.app.handlers.exit_pre
        index = handlers.index(self.preview._before_exit)
        handlers.insert(index, self.before)
        handlers.append(self.after)

    def before(self, *_):
        try:
            assert self.entered.is_set() and not self.resumed.is_set()
            job = self.preview._job
            assert job and bpy.app.is_job_running('RENDER') == (self.phase == 'rendering')
            if self.phase == 'preparing':
                assert job['preparing'] and job['future'].running()
            elif self.phase == 'projection':
                assert job['inspection'].labels.running()
            else:
                assert job['inspection'] and not job['finishing']
            print('INSPECTION EXIT DURING ' + self.phase, flush=True)
        finally:
            self.release.set()

    def after(self, *_):
        assert self.preview._job is None
        if self.phase != 'rendering':
            assert self.resumed.is_set()
        assert not any(t.name.startswith('inspection_') for t in threading.enumerate())
        print('INSPECTION POOL JOINED', flush=True)
