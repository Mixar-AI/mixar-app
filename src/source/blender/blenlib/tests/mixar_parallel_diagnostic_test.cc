/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "BLI_mixar_parallel_diagnostic.hh"
#include <cassert>
#include <vector>

using namespace blender::mixar::parallel;
int main() {
#ifdef _WIN32
  const char *absolute_output = "C:/mixar-diagnostic";
#else
  const char *absolute_output = "/tmp/example";
#endif
  std::vector<const char *> args = {"Mixar",
                                    "--background",
                                    "--factory-startup",
                                    "--disable-autoexec",
                                    "--",
                                    "--mixar-parallel-diagnostic",
                                    "nogil",
                                    absolute_output};
  auto parse = [&] { return diagnostic_mode(int(args.size()), args.data()); };
  assert(parse() == DiagnosticMode::NoGil);
  args[6] = "gil";
  assert(parse() == DiagnosticMode::Gil);
  args[6] = "bad";
  assert(parse() == DiagnosticMode::Invalid);
  args[6] = "nogil";
  for (int i = 1; i <= 4; ++i) {
    auto old = args[i];
    args[i] = "--python";
    assert(parse() == DiagnosticMode::Invalid);
    args[i] = old;
  }
  args[7] = "relative/path";
  assert(parse() == DiagnosticMode::Invalid);
  args[7] = absolute_output;
  args.push_back("--python-expr");
  assert(parse() == DiagnosticMode::Invalid);
  args.pop_back();
  args.pop_back();
  assert(parse() == DiagnosticMode::Invalid);
  args = {"Mixar", "--background", "--factory-startup", "--disable-autoexec",
          "--", "--mixar-parallel-scripts", "nogil", absolute_output, absolute_output};
  assert(parse() == DiagnosticMode::SourceNoGil);
  args[6] = "gil";
  assert(parse() == DiagnosticMode::SourceGil);
  args[8] = "relative-output";
  assert(parse() == DiagnosticMode::Invalid);
  args[8] = absolute_output;
  args[7] = "relative-input";
  assert(parse() == DiagnosticMode::Invalid);
  args[7] = "--mixar-parallel-diagnostic";
  assert(parse() == DiagnosticMode::Invalid);
  args[7] = absolute_output;
  args.push_back("--python");
  assert(parse() == DiagnosticMode::Invalid);
  args = {"Mixar", "--background", "--python", "ordinary.py"};
  assert(parse() == DiagnosticMode::Disabled);
}
