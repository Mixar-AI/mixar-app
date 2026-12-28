# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Run against an isolated Dev harness instance after startup_health. No paid work.

    QA_HARNESS=/path/to/mixar-qa-harness MIXAR_QA_PORT=4826 python3 tests/qa/dynamic_splash_e2e.py

QA_SPLASH_JPEG can point to a real response from GET /api/v1/updates/splash.
Otherwise the fixture uses a solid-color JPEG. Only the splash module's server
getter is replaced during each register call. No production data is changed.
"""

from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import os
from pathlib import Path
import sys
from threading import Event, Thread
import time

from PIL import Image, ImageChops, ImageStat

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import run_scenario

OUT = Path(os.environ.get("QA_SCENARIO_OUT", "/tmp/mixar-splash-qa"))
SETUP = """
import os, sys
from pathlib import Path
assert os.environ.get("MIXAR_QA") == "1"
art = sys.modules["mixar.bootstrap.splash_artwork"]
"""
IDLE = "__import__('sys').modules['mixar.bootstrap.splash_artwork']._pending is None"


def fixture_image():
    if os.environ.get("QA_SPLASH_JPEG"):
        return Path(os.environ["QA_SPLASH_JPEG"]).read_bytes()
    buf = BytesIO()
    Image.new("RGB", (1600, 900), "#2373a9").save(buf, format="JPEG")
    return buf.getvalue()


class Artwork(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/api/v1/updates/splash":
            self.send_error(404)
            return
        assert not self.headers.get("Authorization")
        server = self.server
        server.requests.append(self.headers.get("If-None-Match"))
        server.entered.set()
        server.release.wait(10)
        self.send_response(server.code)
        if server.code == 200:
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("ETag", server.tag)
        self.end_headers()
        if server.code == 200:
            self.wfile.write(server.data)


def show(qa, name):
    qa.eval(SETUP + """
win = drv.main_window()
with bpy.context.temp_override(window=win):
    assert bpy.ops.wm.splash("INVOKE_DEFAULT") == {"FINISHED"}
result = True
""")
    qa.wait("bpy.context.window_manager.mixar_splash_open", timeout=4)
    time.sleep(.35)
    path = OUT / (name + ".png")
    qa.snap(str(path))
    qa.press("ESC")
    qa.wait("not bpy.context.window_manager.mixar_splash_open", timeout=4)
    return str(path)


def restart_bootstrap(qa, server):
    return qa.eval(SETUP + f"""
art.unregister()
original = art.get_server_url
art.get_server_url = lambda: 'http://127.0.0.1:{server.server_port}'
try:
    art.register()
    assert art._pending is not None
    result = dict(selected=art._selected, path=str(art._pending[1]))
finally:
    art.get_server_url = original
""")


def selected(qa):
    return qa.eval(SETUP + "result = os.environ.get(art.SPLASH_ENV)")


def compare_artwork(shots):
    # Sample the interior of the art, excluding version, popup edges and controls.
    regions = []
    for path in shots:
        with Image.open(path) as image:
            w, h = image.size
            regions.append(image.crop((w * .35, h * .23, w * .65, h * .49)).convert("RGB"))

    def difference(left, right):
        return max(ImageStat.Stat(ImageChops.difference(left, right)).mean)

    bundled, published, cached, reset = regions
    assert difference(bundled, published) > 5, "New artwork was never displayed"
    assert difference(published, cached) < 2, "Artwork changed on server failure"
    assert difference(bundled, reset) < 2, "Reset did not restore the original splash"


def run(qa):
    OUT.mkdir(parents=True, exist_ok=True)
    qa.wait(IDLE, timeout=20)
    qa.eval(SETUP + """
assert not os.environ.get(art.SPLASH_ENV) or art._selected
result = True
""")
    # The driver's mode-button detector misses first-run Quick Setup.
    if qa.eval("result = bpy.context.window_manager.mixar_splash_open"):
        qa.press("ESC")
        qa.wait("not bpy.context.window_manager.mixar_splash_open", timeout=4)
    shots = []
    with ThreadingHTTPServer(("127.0.0.1", 0), Artwork) as server:
        server.data = fixture_image()
        server.tag = f'"{sha256(server.data).hexdigest()}"'
        server.code = 200
        server.requests = []
        server.release = Event()
        server.entered = Event()
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            cold = restart_bootstrap(qa, server)
            path = Path(cold["path"])
            assert not cold["selected"] and server.entered.wait(4)
            # Open, draw and dismiss the real popup with HTTP still waiting.
            shots.append(qa.step("bundled_while_downloading", show, qa, "bundled"))
            assert not path.exists() and not selected(qa)
            server.release.set()
            qa.wait(IDLE, timeout=12)
            assert selected(qa) == str(path) and path.read_bytes() == server.data
            shots.append(qa.step("published", show, qa, "published"))

            for code in (304, 503):
                server.code = code
                state = restart_bootstrap(qa, server)
                assert state["selected"] == str(path)
                qa.wait(IDLE, timeout=12)
                assert selected(qa) == str(path) and path.read_bytes() == server.data
            shots.append(qa.step("cached_after_failure", show, qa, "cached"))
            server.code = 204
            restart_bootstrap(qa, server)
            qa.wait(IDLE, timeout=12)
            assert not selected(qa) and not path.exists()
            assert server.requests == [None, server.tag, server.tag, server.tag]
            shots.append(qa.step("reset", show, qa, "reset"))
        finally:
            server.release.set()
            server.shutdown()
            qa.eval(SETUP + "art.unregister()\nart.register()\nresult = True")
    qa.step("compare_artwork", compare_artwork, shots)
    return {"screenshots": shots, "etag": server.tag}


if __name__ == "__main__":
    run_scenario("dynamic_splash", run)
