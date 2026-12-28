/* SPDX-FileCopyrightText: Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

static void data_pair_checks(int h, auto block)
{
  using namespace blender;
  struct Body {
    ID id{77};
    void *first, *second;
    ID *link;
    uint64_t scalar;
  };
  static SDNA::Struct layout{4, 0, {}};
  auto &dna = *const_cast<SDNA *>(DNA_sdna_current_get());
  dna.structs.resize(5);
  dna.structs[4] = &layout;
  dna.types.push_back("Body");
  dna.types_size.push_back(sizeof(Body));
  ID link{78}, other{79};
  int values[] = {3, 7, 3, 7};
  Body body{{77}, nullptr, nullptr, &link, 0};
  auto run = [&](int first, int second) {
    body.first = values + first;
    body.second = values + second;
    auto bytes = block(ID_OB, body);
    const int type = 4;
    memcpy(bytes.data() + (h == 32 ? 4 : 16), &type, 4);
    for (int index : {first, second}) {
      auto data = block(BLO_CODE_DATA, values[index]);
      bytes.insert(bytes.end(), data.begin(), data.end());
    }
    return bytes;
  };
  undo_tabs::pair_offsets = {offsetof(Body, first), offsetof(Body, second)};
  undo_tabs::link_offsets = {offsetof(Body, link)};
  body.scalar = uint64_t(values);
  const auto saved = run(0, 1);
  auto equal = [&](const auto &live) {
    const int split = h + sizeof(Body) + 11;
    Chunk tail{nullptr, 77, live.data() + split, live.size() - split};
    Chunk a{&tail, 77, live.data(), size_t(split)};
    Chunk b{nullptr, 77, saved.data(), saved.size()};
    undo_tabs::DataPairs ids;
    Vector<UndoWalkIDs::Recalc> tags;
    undo_tabs::MoveComparison check(ids, tags, body.id);
    return check.matches({&a, &b}, h);
  };
  auto body_equal = [&](const auto &live) {
    const auto original = live;
    const size_t split = h + sizeof(Body) + 11;
    Chunk tail{nullptr, 77, live.data() + split, live.size() - split};
    Chunk a{&tail, 77, live.data(), split}, b{nullptr, 77, saved.data(), saved.size()};
    a.is_identical = tail.is_identical = true;
    const bool result = undo_tabs::same_library_body(body.id, {&a, &b}, sizeof(Body));
    assert(live == original);
    return result;
  };
  assert(equal(run(2, 3)));
  assert(body_equal(run(2, 3)));
  assert(!body_equal(run(2, 2)));
  body.id.recalc_up_to_undo_push = 7;
  assert(body_equal(run(2, 3)));
  body.id.recalc_up_to_undo_push = 0;
  {
    /* Private keys can move alongside a real scalar edit. The comparison
     * stream keeps that edit and both sets of directional tags. */
    body.scalar++;
    body.id.recalc = 8;
    auto live = run(2, 3);
    assert(!body_equal(live));
    Chunk a{nullptr, 77, live.data(), live.size()}, b{nullptr, 77, saved.data(), saved.size()};
    UndoTabReuse::Projection out;
    assert(undo_tabs::project_owned(body.id, {&a, &b}, sizeof(Body), 0, out));
    auto expected = live;
    body.scalar--;
    body.id.recalc = 0;
    memcpy(expected.data() + h + offsetof(Body, scalar), &body.scalar, sizeof(body.scalar));
    memcpy(expected.data() + h + offsetof(ID, recalc), &body.id.recalc, sizeof(body.id.recalc));
    assert(out.live == live && out.saved == expected);
  }
  body.scalar = uint64_t(values + 2);
  assert(!equal(run(2, 3)));
  body.scalar = uint64_t(values);
  assert(!equal(run(2, 2)));
  undo_tabs::DataPairs pairs;
  assert(pairs.add(1, 2) && !pairs.add(3, 2));
  assert(!pairs.matches(2, 2));
  assert(!equal(run(1, 0)));
  values[3] ^= 1;
  assert(!body_equal(run(2, 3)));
  assert(!equal(run(2, 3)));
  values[3] ^= 1;
  body.link = &other;
  assert(!body_equal(run(2, 3)));
  assert(!equal(run(2, 3)));
  body.link = &link;
  auto current = run(2, 3);
  const size_t first = h + sizeof(Body);
  for (size_t off : {first + (h == 32 ? 4 : 16),
                     first + (h == 32 ? 16 : 4),
                     first + (h == 32 ? 24 : 20),
                     first + 8})
  {
    current[off] ^= 1;
    assert(!equal(current));
    current[off] ^= 1;
  }
  memcpy(current.data() + h + offsetof(Body, second), &body.first, 8);
  assert(!equal(current));
  undo_tabs::pair_offsets.clear();
  undo_tabs::link_offsets.clear();
}
