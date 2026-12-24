/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "BLI_map.hh"
#include "BLI_vector.hh"

namespace blender {
struct ID;
struct Main;
struct Material;
struct Object;

namespace bke {

/* Operation-local. Existing objects must keep their data pointers.
 * Register new mesh duplicates before editing their slots. */
class MaterialSlotUsers {
  struct Users {
    Vector<Object *, 1> objects;
    int synced_length = -1;
  };
  Map<ID *, Users> users_;

 public:
  void ensure(Main &main);
  void added(Object &ob);
  void clear(Main &main, ID &data);
  void assign_array(Main *main, Object *ob, Material ***array, int length, bool object_only);
  bool remove_slot(Main *main, Object *ob);
  int remove_unused(Main *main, Object *ob);
  int remove_all(Main *main, Object *ob);
  void sync(Main &main, ID &data);
  void assign(Main &main, Object &ob, Material *material, short slot);
};

}  // namespace bke
}  // namespace blender
