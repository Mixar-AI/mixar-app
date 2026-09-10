/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

struct bContext;
bool BPY_parallel_diagnostic_configure(int argc, const char **argv);
bool BPY_parallel_diagnostic_active();
bool BPY_parallel_source_active();
bool BPY_parallel_diagnostic_no_gil();
/** Explicit experimental normal-GUI runtime, separate from isolated
 * diagnostics. */
bool BPY_parallel_gui_no_gil();
/** Opted-in runtime with the GIL retained, for matched lifecycle controls. */
bool BPY_parallel_gui_gil_control();
const char *BPY_parallel_diagnostic_output();
const char *BPY_parallel_source_input();
int BPY_parallel_diagnostic_run(bContext *C);
void BPY_parallel_source_cleanup(bContext *C); // Before Main/editor teardown.
bool BPY_parallel_source_host_probe(bContext *C); // Fixed diagnostic only.
