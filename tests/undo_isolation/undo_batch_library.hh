/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Test both a UI reference and a linked reference to the local removal.
 * The archive member has a full typed run, the ordinary link only ID. */
Mesh library, archive;
ID linked{ID_ME, n + 9, true};
library.id = {ID_LI, n + 8};
archive.id = {ID_ME, n + 10, true};
archive.id.flag = ID_FLAG_LINKED_AND_PACKED;
archive.id.recalc_up_to_undo_push = 9;
main.libraries.append(&library.id);
for (ID *id : {&library.id, &linked, &archive.id}) {
  ids.append(id);
  const auto size = id == &linked ? sizeof(ID) : sizeof(Mesh);
  file.chunks.append({id->session_uid, reinterpret_cast<const char *>(id), size});
}
edited = 10;
strcpy(target[edited - 1].id.name, "MErenamed");
auto attempt = [&] { return BLO_undo_read_batch(main, file, 1, [] { ++setups; }); };
const auto initial = main.list;
ui_link = &old[2].id;
for (ID *owner : {&live[0], &linked}) {
  link_owner = owner;
  assert(!attempt() && !reads && main.list == initial);
}
ui_link = nullptr;
file.chunks.back().size = sizeof(ID);
assert(!attempt() && !reads && main.list == initial);
file.chunks.back().size = sizeof(Mesh);
assert(!archive.id.recalc);

for (uint uid : {3u, uint(edited)}) {
  protected_uid = uid;
  assert(!attempt() && !reads && !setups && !swaps && main.list == initial);
}
protected_uid = 0;
