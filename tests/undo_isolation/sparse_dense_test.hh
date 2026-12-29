/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

void dense_reader()
{
  Graph x(1024);
  x.g.is_active = false;
  auto &work = x.g.time.work;
  for (int i = 1; i < 1024; ++i)
    x.link(0, i);
  x.g.time.layer.reader = true;
  x.tag(0);
  x.update();
  assert(work.dense && work.reseed && x.trace.size() == 1024 && !work.full);
  auto reference = x.trace;
  option("MIXAR_DEG_EVAL_FULL", true);
  x.tag(0);
  x.update();
  assert(work.full && !work.dense && x.trace == reference);
  option("MIXAR_DEG_EVAL_FULL", false);
  x.g.time.layer.reader = true;
  x.tag(0);
  x.update();
  assert(work.dense && x.trace == reference);
  x.tag(73);
  x.update();
  assert(!work.stock_schedule() && x.trace.size() == 1 && x.trace.front().second == 73);
  work.choose_scheduler(true, 1024, 1024, 900);
  assert(!work.dense);
  work.choose_scheduler(false, 1024, 1024, 0);
  assert(!work.dense);
}
