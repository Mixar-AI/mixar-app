# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Undo reloads a picture only when its packed source changed, never for the recovery save's copy.

Compiles the production rule from readfile_image_undo.hh against minimal picture types. A reload
drops the live pixels, so a recovery save between two undo steps must not count as a change: the
paint it copied is still unsaved.
"""

import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

RULE = Path(__file__).parents[2] / "src/source/blender/blenloader/intern/readfile_image_undo.hh"

TYPES = r'''
#include <cassert>
template<class T> struct ListBaseT { T *head = nullptr; const void *first() const { return head; } };
struct PackedFile { const void *data = nullptr; int size = 0; };
struct ImagePackedFile { ImagePackedFile *next = nullptr; PackedFile *packedfile = nullptr; int view = 0, tile_number = 0; };
struct Image { PackedFile *packedfile = nullptr; ListBaseT<ImagePackedFile> packedfiles, autosave_packedfiles; };
'''

CHECKS = r'''
int main() {
  using blender::blo::image_packed_sources_changed;
  int saved = 0, repacked = 0, recovery = 0;
  PackedFile saved_file{&saved, 4}, same_bytes{&saved, 4}, repacked_file{&repacked, 4}, recovery_file{&recovery, 4};
  ImagePackedFile saved_entry{nullptr, &saved_file}, same_entry{nullptr, &same_bytes};
  ImagePackedFile repacked_entry{nullptr, &repacked_file}, recovery_entry{nullptr, &recovery_file};
  Image restored, live;
  restored.packedfiles.head = &saved_entry;
  live.packedfiles.head = &same_entry;
  assert(!image_packed_sources_changed(restored, live));

  /* A recovery save after the undo step was written, and one before it: the paint stays. */
  live.autosave_packedfiles.head = &recovery_entry;
  assert(!image_packed_sources_changed(restored, live));
  assert(!image_packed_sources_changed(live, restored));

  /* A real repack still reloads, with or without a recovery copy. */
  live.packedfiles.head = &repacked_entry;
  assert(image_packed_sources_changed(restored, live));
  live.autosave_packedfiles.head = nullptr;
  assert(image_packed_sources_changed(restored, live));
  live.packedfiles.head = nullptr;
  assert(image_packed_sources_changed(restored, live));
}
'''


def test_recovery_copy_is_not_a_changed_source(tmp_path):
    compiler = shutil.which(os.getenv("CXX", "c++"))
    if not compiler or sys.platform == "win32":
        pytest.skip("requires standalone c++")
    rule = "\n".join(line for line in RULE.read_text().splitlines() if not line.startswith(("#include", "#pragma")))
    source = tmp_path / "check.cc"
    source.write_text(TYPES + rule + CHECKS)
    subprocess.run([compiler, "-std=c++20", "-UNDEBUG", str(source), "-o", str(tmp_path / "check")], check=True)
    subprocess.run([str(tmp_path / "check")], check=True)
