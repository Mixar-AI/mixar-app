/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup creator
 *
 * The symbolication block of the crash log (`mixar.crash.txt`).
 *
 * Blender's crash log names frames as symbol + offset, which a stripped
 * release binary can only answer with the nearest global symbol (macOS,
 * Linux) or nothing at all (Windows without a PDB). This block adds what an
 * offline symbolizer needs to turn every frame into function + file:line:
 *
 *   # mixar symbolication v1
 *   mixar_version 4.3.7
 *   git_sha 0123456789abcdef...
 *   arch arm64
 *   image base=0x100a4c000 vmaddr=0x100000000 size=0x7a1c000 id=<debug id> name=Mixar
 *   frame 0 0x0000000102a52578
 *   ...
 *
 * `id` is the debug id the release pipeline files the symbols under: the
 * Mach-O LC_UUID (macOS), the GNU build-id (Linux) or the PDB GUID + age
 * (Windows), all lower-case hex without separators. Only images that hold a
 * frame are listed, by file name only (never a path).
 *
 * Written from inside the crash handler, after the existing backtrace, with
 * fixed-size buffers and no allocation.
 */

#pragma once

#include <cstdio>

#ifdef __cplusplus
extern "C" {
#endif

/**
 * Append the symbolication block to `fp`.
 * \param os_info: `EXCEPTION_POINTERS *` on Windows (frames are walked from
 * the faulting context), unused elsewhere (the current stack is walked).
 */
void mixar_crash_info_write(FILE *fp, const void *os_info);

/**
 * Take the stacks of all other threads (Windows x64; nothing elsewhere).
 * Call it once, first thing in the crash handler: every step before it is
 * time in which the thread that caused the crash moves on.
 */
void mixar_crash_state_capture(void);

/**
 * Append the process state (Windows x64; nothing elsewhere): CPU model,
 * registers and code bytes at the crash, and the captured threads.
 *
 *   # mixar process state v1
 *   cpu_model Intel(R) Core(TM) i7-9750H CPU @ 2.60GHz
 *   cpu family=6 model=158 stepping=10 logical=12
 *   crashed_thread 4242
 *   register rip 0x00007ff6a1d2c3d4
 *   code 0x00007ff6a1d2c3c4 <48 bytes from 16 before rip, hex>
 *   image base=.. vmaddr=.. size=.. id=.. name=..
 *   threads captured=41 total=41
 *   thread 5012 5016 5020
 *   pc 0 0x00007ffa6e68d4e4
 *
 * Threads with the same stack share one entry. Write it last: the parts of
 * the log that every reader depends on are then already on disk.
 */
void mixar_crash_state_write(FILE *fp, const void *os_info);

#ifdef __cplusplus
}
#endif
