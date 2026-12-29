#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Offline Windows Dev QA. Launch qa_server.py without event simulation.

Use an isolated profile and set QA_HARNESS, MIXAR_QA_PORT, QA_SCENARIO_OUT.
QA_EXPECT_FIXES=0 records a baseline. No real editor registration is touched.
"""

import inspect
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from windows_glass_fixture import resize, windows
from lib import run_scenario


def _measure(seconds):
    import time
    start, cpu = time.perf_counter(), time.process_time()
    previous = start
    intervals = []
    while time.perf_counter() - start < seconds:
        yield .02
        now = time.perf_counter()
        intervals.append(1000 * (now - previous))
        previous = now
    intervals.sort()
    return dict(samples=len(intervals), tick_p95_ms=intervals[int(.95 * len(intervals))],
                tick_max_ms=intervals[-1], cpu_seconds=time.process_time() - cpu)


def _discover(folder):
    import importlib.util
    import time
    from mixar.modules.common.utils.threads import submit_refresh
    from mixar.modules.space_mixie_chat.core import engine_link

    def probe():
        # Keep the normal editor refresh timer independent of our test data.
        spec = importlib.util.spec_from_file_location(
            engine_link.__package__ + '._qa_link', engine_link.__file__)
        link = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(link)
        link.LINK_DIR = folder
        start = time.perf_counter()
        live = [row['project_name'] for row in link.adapters()]
        return dict(projects=live, elapsed_ms=1000 * (time.perf_counter() - start))

    future = submit_refresh(probe)
    deadline = time.monotonic() + 10
    while not future.done():
        assert time.monotonic() < deadline, 'Discovery did not finish'
        yield .02
    return future.result()


def _bitmap(folder):
    import io
    from pathlib import Path
    from statistics import median
    import time
    from PIL import Image
    from mixar.modules.common.utils.threads import submit_refresh
    from mixar.modules.space_mixie_chat.core.clipboard_image import _win_dib_to_png

    def measure():
        # A real screenshot as CF_DIB, without reading or replacing the user's clipboard.
        view = Image.open(Path(folder) / 'ready.png').convert('RGB').resize((3840, 2160))
        data = io.BytesIO()
        view.save(data, 'DIB')
        bitmap = data.getvalue()
        path = Path(folder) / 'paste.png'
        elapsed = []
        for _ in range(3):
            start = time.perf_counter()
            _win_dib_to_png(bitmap, str(path))
            elapsed.append(1000 * (time.perf_counter() - start))
        with Image.open(path) as pasted:
            assert pasted.tobytes() == view.tobytes(), 'Pasted image changed'
        return dict(median_ms=median(elapsed), bytes=path.stat().st_size)

    future = submit_refresh(measure)
    deadline = time.monotonic() + 15
    while not future.done():
        assert time.monotonic() < deadline, 'Bitmap conversion did not finish'
        yield .02
    return future.result()


def _editors(qa, root):
    with tempfile.TemporaryDirectory(dir=root) as folder, socket.socket() as live, socket.socket() as closed:
        for sock in (live, closed):
            sock.bind(('127.0.0.1', 0))
        live.listen(5)

        def register(name, pid, sock):
            data = dict(engine='godot', project_name=name, token='fixture',
                        pid=pid, port=sock.getsockname()[1])
            (Path(folder) / (name + '.json')).write_text(json.dumps(data))

        register('running', os.getpid(), live)
        for index in range(5):
            with subprocess.Popen([sys.executable, '-c', 'pass'],
                                  creationflags=subprocess.CREATE_NO_WINDOW) as child:
                assert child.wait(timeout=10) == 0
                # Four stale ports plus one that an unrelated process now owns.
                register(f'exited-{index}', child.pid, closed if index < 4 else live)
        return qa.eval(inspect.getsource(_discover) + f'\nresult=_discover({folder!r})')


def _resize(pid):
    def main():
        return max((w for w in windows(pid) if not w.get('role')),
                   key=lambda w: w['rect'][2] - w['rect'][0])

    window = main()
    x, y, right, bottom = window['rect']
    width, height = right - x, bottom - y
    timings = []
    try:
        for step in range(8):
            start = time.perf_counter()
            resize(window['hwnd'], width - 12 * (step + 1), height - 6 * (step + 1))
            timings.append(1000 * (time.perf_counter() - start))
        assert main()['rect'] != window['rect']
    finally:
        resize(window['hwnd'], width, height)
    assert main()['rect'] == window['rect']
    return timings


def run(qa):
    out = Path(os.environ['QA_SCENARIO_OUT']).resolve()
    out.mkdir(exist_ok=True, parents=True)
    qa.wait("getattr(__import__('bootstrap'), '_ui_loading_complete', False)")
    result = qa.eval("""import bootstrap, os
assert not bpy.app.use_event_simulate
result = dict(pid=os.getpid(), queued=len(bootstrap._ui_files_queue),
              registered=len(bootstrap._loaded_ui_modules), failed=len(bootstrap._ui_failed_modules))
""")
    assert result['registered'] and not result['failed'], result
    qa.snap(str(out / 'ready.png'))
    result['editors'] = _editors(qa, out)
    result['bitmap'] = qa.eval(inspect.getsource(_bitmap) + f'\nresult=_bitmap({str(out)!r})')
    result['resize_ms'] = _resize(result['pid'])
    qa.eval('def settle():\n    yield 1.0\n    return True\nresult=settle()')
    result['idle'] = qa.eval(inspect.getsource(_measure) + '\nresult=_measure(5)')
    qa.snap(str(out / 'restored.png'))
    (out / 'windows-performance.json').write_text(json.dumps(result, indent=2))
    print('Editor discovery', result['editors'], 'idle p95 ms', result['idle']['tick_p95_ms'])
    if os.environ.get('QA_EXPECT_FIXES', '1') != '0':
        assert result['editors']['projects'] == ['running'], result['editors']
        assert result['editors']['elapsed_ms'] < 300, result['editors']
    return dict(editors=result['editors'], bitmap=result['bitmap'], idle=result['idle'])


if __name__ == '__main__':
    run_scenario('windows_performance', run)
