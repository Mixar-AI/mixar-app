# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Exercise the overlay's actual context factory against the pinned Linux Embree."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
LIBS = ROOT / "upstream/lib/linux_x64"
SOURCE = ROOT / "src/source/blender/blenkernel/intern/bvh.cc"


class TestBVHDevice(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "linux" and shutil.which("c++") and
                         (LIBS / "embree/lib/libembree4.so").is_file(),
                         "needs the pinned Linux Embree and a C++ compiler")
    def test_device_failure_and_scene_lifetime(self):
        source = SOURCE.read_text(encoding="utf-8")
        callbacks = source[source.index("static void rtc_error_func"):source.index("static bool rtc_progress_func")]
        factory = source[source.index("struct BvhBuildContext"):source.index("static void build_context_commit")]
        # Force a failed creation before any callback runs. A fresh process per case
        # gives each run its own function-local static.
        program = """
#include <embree4/rtcore.h>
#include <cassert>
#include <memory>
#include <vector>
static bool fail;
static int creations;
static RTCDevice new_device(const char *config) {
  ++creations;
  return fail ? nullptr : rtcNewDevice(config);
}
#define rtcNewDevice new_device
""" + callbacks + factory + """
int main(int argc, char **) {
  fail = argc > 1;
  if (fail) {
    auto ctx = build_context_create();
    assert(!ctx.device && !ctx.scene && creations == 1);
    return 0;
  }
  std::vector<BvhBuildContext> live;
  for (int i = 0; i < 1200; ++i) {
    auto ctx = build_context_create();
    assert(ctx.device && ctx.scene && creations == 1);
    live.push_back(ctx);
  }
  for (auto ctx : live) {
    rtcCommitScene(ctx.scene);
    assert(rtcGetDeviceError(ctx.device) == RTC_ERROR_NONE);
    rtcReleaseScene(ctx.scene);
    rtcReleaseDevice(ctx.device);
  }
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "factory"
            subprocess.run(["c++", "-std=c++17", "-x", "c++", "-", "-o", exe,
                            "-I", LIBS / "embree/include", "-L", LIBS / "embree/lib",
                            "-lembree4", "-Wl,--allow-shlib-undefined"],
                           input=program, text=True, check=True)
            env = dict(os.environ, LD_LIBRARY_PATH=os.pathsep.join(map(str, LIBS.glob("*/lib"))))
            for args in ([exe, "fail"], [exe]):
                subprocess.run(args, cwd=tmp, env=env, check=True, timeout=30)


if __name__ == "__main__":
    unittest.main()
