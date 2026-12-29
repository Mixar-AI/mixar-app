# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Read a scene block while the allocator refuses memory (mixar-backend#2320).

Compiles the real `read_native_block`, `BLO_undo_read_value` and `read_struct` from the overlay's
`readfile.cc`. Only the allocator, the file and the DNA tables around them are stand-ins."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

READFILE = Path(__file__).resolve().parents[1] / "src/source/blender/blenloader/intern/readfile.cc"

HARNESS = r"""
#include <climits>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <vector>
#include <sys/types.h>

#define USE_BHEAD_READ_ON_DEMAND
#define BLI_assert(...)
#define BLI_STATIC_ASSERT(a, msg) static_assert(a, msg);
#define POINTER_OFFSET(v, ofs) ((void *)((char *)(v) + (ofs)))
#define CHECK(x) \
  do { \
    if (!(x)) { \
      fprintf(stderr, "line %d: %s\n", __LINE__, #x); \
      exit(1); \
    } \
  } while (0)
using off64_t = int64_t;

/* The allocator under test conditions, and a copy that reports a null target instead of a
 * platform-dependent crash. */
bool refuse = false;
int live = 0;
void *MEM_new_uninitialized_aligned(size_t size, size_t, const char *)
{
  if (refuse) {
    return nullptr;
  }
  ++live;
  return malloc(size);
}
void MEM_delete_void(void *p) { --live; free(p); }
template<class T> void MEM_delete(T *p) { MEM_delete_void(p); }
void *copy_checked(void *dst, const void *src, size_t size)
{
  if (!dst) {
    fprintf(stderr, "copied %zu bytes into a null block\n", size);
    exit(3);
  }
  return memmove(dst, src, size);
}
#define memcpy copy_checked

enum { FD_FLAGS_SWITCH_ENDIAN = 1, FD_FLAGS_FILE_OK = 2 };
enum { SDNA_CMP_REMOVED, SDNA_CMP_EQUAL, SDNA_CMP_NOT_EQUAL };
constexpr int SDNA_RAW_DATA_STRUCT_INDEX = 0;
struct Main {};
struct SDNA { std::vector<int> structs; };
struct FileData {
  int flags = FD_FLAGS_FILE_OK;
  Main *bmain = nullptr;
  std::unique_ptr<SDNA> filesdna;
  const char *compflags;
  void *reconstruct_info = nullptr;
};
struct BHead { int code, SDNAnr; const void *old; int64_t len, nr; };
SDNA current{{0, 16}};
const SDNA *DNA_sdna_current_get() { return &current; }
int DNA_struct_size(const SDNA *dna, int i) { return dna->structs[i]; }
int DNA_struct_alignment(const SDNA *, int) { return 16; }
void blo_readfile_invalidate(FileData *, Main *, const char *) {}
const char *get_alloc_name(FileData *, BHead *, const char *name, int) { return name; }
void *DNA_struct_reconstruct(void *, int, int, const void *, const char *, int64_t *) { abort(); }

@BHEADN@
BHead *blo_bhead_read_full(FileData *, BHead *) { abort(); }
int file_reads = 0;
bool blo_bhead_read_data(FileData *, BHead *bh, void *buf)
{
  ++file_reads;
  copy_checked(buf, "FEDCBA9876543210", bh->len);
  return true;
}

@HELPERS@
@READ_STRUCT@

int main()
{
  const char saved[] = "0123456789ABCDEF";
  const char compare[] = {SDNA_CMP_EQUAL, SDNA_CMP_EQUAL};
  struct Block { BHeadN head; char data[16]; } block{};
  static_assert(offsetof(Block, data) == sizeof(BHeadN));
  block.head.bhead = {0, 1, nullptr, 16, 1};
  copy_checked(block.data, saved, 16);

  /* `in_memory`: the block is already loaded and gets copied. Otherwise it is read from the file
   * straight into the new block. */
  for (bool in_memory : {true, false}) {
    block.head.has_data = in_memory;
    for (bool no_memory : {false, true}) {
      FileData fd;
      fd.filesdna = std::make_unique<SDNA>(current);
      fd.compflags = compare;
      refuse = no_memory;
      file_reads = 0;
      int64_t size = -1;
      void *result = read_struct(&fd, &block.head.bhead, "test", 0, &size);
      if (no_memory) {
        /* A clean failure: no block, no size, and the file is marked as not readable. */
        CHECK(!result && size == -1 && !file_reads && !(fd.flags & FD_FLAGS_FILE_OK));
      }
      else {
        CHECK(result && size == 16 && (fd.flags & FD_FLAGS_FILE_OK));
        CHECK(!memcmp(result, in_memory ? saved : "FEDCBA9876543210", 16));
        MEM_delete_void(result);
      }
      CHECK(live == 0);
    }
  }

  /* The undo reader gets null, never a block with the wrong content. */
  refuse = true;
  CHECK(!BLO_undo_read_value(1, saved, 16) && live == 0);
  refuse = false;
  void *value = BLO_undo_read_value(1, saved, 16);
  CHECK(value && !memcmp(value, saved, 16));
  MEM_delete_void(value);
  CHECK(!BLO_undo_read_value(1, saved, 15) && live == 0);
  puts("done");
}
"""


def _between(source: str, start: str, end: str) -> str:
    assert source.count(start) == 1, start
    at = source.index(start)
    return source[at:source.index(end, at)]


def test_a_refused_allocation_is_never_written_to(tmp_path):
    compiler = shutil.which("c++") or shutil.which("clang++") or shutil.which("g++")
    if not compiler:
        pytest.skip("no C++ compiler")
    source = READFILE.read_text(encoding="utf-8").replace("\r\n", "\n")
    parts = {
        "BHEADN": _between(source, "struct BHeadN {", "\n/**"),
        "HELPERS": _between(source, "static void *read_native_block(", "bool BLO_undo_read_modifiers("),
        "READ_STRUCT": _between(source, "static void *read_struct(\n    FileData *fd, BHead *bh, const char *blockname, "
                                "const int id_type_index, int64_t *r_alloc_len)\n{", "/** Like #read_struct"),
    }
    program = tmp_path / "low_memory.cc"
    program.write_text(re.sub(r"@(\w+)@", lambda m: parts[m[1]], HARNESS), encoding="utf-8")
    binary = tmp_path / "low_memory"
    subprocess.run([compiler, "-std=c++20", "-w", str(program), "-o", str(binary)], check=True)
    result = subprocess.run([str(binary)], capture_output=True, text=True)
    assert result.returncode == 0 and result.stdout == "done\n", result.stderr
