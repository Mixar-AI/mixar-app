/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

static thread_local std::string retain_stats;
static int rna_outliner_retain_length(PointerRNA * /*ptr*/)
{
  retain_stats = outliner_stats::json();
  return int(retain_stats.size());
}
static int rna_draw_retain_length(PointerRNA * /*ptr*/)
{
  retain_stats = draw_retain::counters.json();
  return int(retain_stats.size());
}
static void rna_draw_retain_get(PointerRNA * /*ptr*/, char *value)
{
  memcpy(value, retain_stats.c_str(), retain_stats.size() + 1);
  retain_stats.clear();
}
static void rna_draw_retain_invalidate(wmWindowManager * /*wm*/)
{
  ++draw_retain::forced;
}
