/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <cstring>
#include <filesystem>

namespace blender::mixar::parallel {
enum class DiagnosticMode {
  Disabled,
  Gil,
  NoGil,
  SourceGil,
  SourceNoGil,
  Invalid
};

/** Strict isolated entry. External sources have a separate manifest mode;
 * neither mode admits extra expressions, startup scripts or extensions. */
inline DiagnosticMode diagnostic_mode(int argc, const char *const *argv) {
  constexpr const char *marker = "--mixar-parallel-diagnostic";
  constexpr const char *source_marker = "--mixar-parallel-scripts";
  bool requested = false, sources = false;
  for (int i = 1; i < argc; ++i) {
    requested |= argv[i] && std::strcmp(argv[i], marker) == 0;
    sources |= argv[i] && std::strcmp(argv[i], source_marker) == 0;
  }
  if (!requested && !sources) {
    return DiagnosticMode::Disabled;
  }
  if ((requested && sources) || argc != (sources ? 9 : 8) || !argv[7] ||
      (sources && !argv[8])) {
    return DiagnosticMode::Invalid;
  }
  const char *required[] = {"--background", "--factory-startup",
                            "--disable-autoexec", "--",
                            sources ? source_marker : marker};
  for (int i = 0; i < 5; ++i) {
    if (!argv[i + 1] || std::strcmp(argv[i + 1], required[i]) != 0) {
      return DiagnosticMode::Invalid;
    }
  }
  if (!std::filesystem::path(argv[7]).is_absolute() ||
      (sources && !std::filesystem::path(argv[8]).is_absolute())) {
    return DiagnosticMode::Invalid;
  }
  if (argv[6] && std::strcmp(argv[6], "gil") == 0) {
    return sources ? DiagnosticMode::SourceGil : DiagnosticMode::Gil;
  }
  if (argv[6] && std::strcmp(argv[6], "nogil") == 0) {
    return sources ? DiagnosticMode::SourceNoGil : DiagnosticMode::NoGil;
  }
  return DiagnosticMode::Invalid;
}
} // namespace blender::mixar::parallel
