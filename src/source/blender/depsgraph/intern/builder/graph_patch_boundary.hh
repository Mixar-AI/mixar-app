/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "graph_patch_diff.hh"
#include <string_view>

namespace blender::deg::patch {

/* Only call for owners present in the stock probe. The probe seals
 * embedded links, operation names, time edges and socket dependencies.
 * A direct material slot on another user remains in that user's row. */
inline bool seal_shading(Shape &shape)
{
  if (!shape.locked || (shape.kind != Kind::Material && shape.kind != Kind::Shader &&
                        shape.kind != Kind::Image))
    return false;
  shape.kind = Kind::Opaque;
  shape.locked = false;
  shape.data = nullptr;
  shape.first = shape.count = shape.attributes = 0;
  return true;
}

/* Accept a single, resolved, local shape value. Quoted or escaped
 * names require the stock RNA resolver. */
template<class Blocks> bool key_channel(const Blocks &blocks, std::string_view path)
{
  constexpr std::string_view prefix = "key_blocks[\"";
  constexpr std::string_view suffix = "\"].value";
  if (!path.starts_with(prefix) || !path.ends_with(suffix) ||
      path.size() <= prefix.size() + suffix.size())
    return false;
  path.remove_prefix(prefix.size());
  path.remove_suffix(suffix.size());
  if (path.find_first_of("\\\"") != std::string_view::npos)
    return false;
  for (const auto &block : blocks)
    if (path == block.name)
      return true;
  return false;
}

template<class Operation>
bool same_mute(const Operation *live, const Operation *built, unsigned mask)
{
  return live && built && !((unsigned(live->flag) ^ unsigned(built->flag)) & mask);
}

}  // namespace blender::deg::patch
