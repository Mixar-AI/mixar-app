/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Inside writefile.cc. This is a synchronous read barrier. Borrow only audited,
 * disjoint inputs, never Main. All callbacks see real disk semantics. */
namespace disk_encode {

struct DiskPart final : WriteWrap {
  DiskTokens plan;
  std::vector<char> data;
  bool overflow = false;
  struct Call {
    size_t size;
    const void *array;
    const ImplicitSharingInfo *owner;
    bool operator==(const Call &) const = default;
  };
  std::vector<Call> calls;

  explicit DiskPart(const WriteData &parent, bool serial = false) : plan(parent)
  {
    native_recovery = parent.ww && parent.ww->native_recovery;
    tokens = serial ? nullptr : &plan;
    use_buf = false;
    user_save = true;
    range_output = true;
    data.reserve(256 * 1024);
  }
  bool open(const char *) override { return true; }
  bool close() override { return true; }
  bool write(const void *ptr, size_t len) override
  {
    /* Numeric mesh payloads are already in final form. Their live storage
     * outlasts this barrier. Only a validated owner may outlive publish().
     * plan.position counts only copied bytes, like snapshot remap offsets. */
    if (numeric_array && len >= 1024 &&
        ((ptr == packed_data && len == packed_size && packed_owner) ||
         (ptr == range_array && len == range_bytes)))
    {
      calls.push_back({len, ptr, ptr == packed_data ? packed_owner : nullptr});
      return true;
    }
    if (len > 4 * BlendSnapshot::compression_size - data.size()) {
      overflow = true;
      return false;
    }
    const char *src = static_cast<const char *>(ptr);
    data.insert(data.end(), src, src + len);
    calls.push_back({len, nullptr, nullptr});
    plan.position += len;
    return true;
  }

  /* The global writer alone arbitrates collisions. Even IDs without a miss
   * reset next_id_hint, which also governs the blocks after the last ID. */
  bool resolve(WriteData &parent)
  {
    std::vector<uint64_t> values(plan.requests.size());
    for (size_t i = 0; i < plan.starts.size(); ++i) {
      parent.stable_address_ids.next_id_hint = plan.starts[i].hint;
      const size_t end = i + 1 == plan.starts.size() ? values.size() : plan.starts[i + 1].first;
      for (size_t j = plan.starts[i].first; j < end; ++j) {
        values[j] = get_address_id_int(parent, plan.requests[j]);
      }
    }
    for (size_t offset : plan.offsets) {
      if (offset > data.size() || data.size() - offset < sizeof(uint64_t)) {
        return false;
      }
      uint64_t index;
      memcpy(&index, data.data() + offset, sizeof(index));
      index ^= DiskTokens::tag;
      if (index >= values.size()) {
        return false;
      }
      memcpy(data.data() + offset, &values[index], sizeof(index));
    }
    return true;
  }

  void publish(WriteData &parent) const
  {
    size_t offset = 0;
    for (const Call &call : calls) {
      if (!call.array) {
        mywrite(&parent, data.data() + offset, call.size);
        offset += call.size;
        continue;
      }
      WriteWrap &wrap = *parent.ww;
      wrap.numeric_array = true;
      wrap.packed_data = call.array;
      wrap.packed_size = call.size;
      wrap.packed_owner = call.owner;
      mywrite(&parent, call.array, call.size);
      wrap.numeric_array = false;
      wrap.packed_data = nullptr;
      wrap.packed_owner = nullptr;
    }
  }
};

static bool eligible(const ID &id)
{
  if (!write_ranges::properties_safe(id.properties) ||
      !write_ranges::properties_safe(id.system_properties))
  {
    return false;
  }
  if (id.id_type() != ID_ME) {
    return true;
  }
  /* Unlike undo we actually invoke the array callbacks. Exclude nested
   * CustomData and conversion to legacy skin layers. MeshKeys makes
   * generated attribute descriptors independent of the task stack. */
  const Mesh &me = id_cast<const Mesh &>(id);
  const auto &attrs = me.attribute_storage.wrap();
  return !me.vert_data.totlayer && !me.edge_data.totlayer && !me.face_data.totlayer &&
         !me.corner_data.totlayer && !attrs.lookup("skin_modifier_radius");
}

struct Part {
  int64_t count = 0;
  bool off_main = false;
  std::unique_ptr<BlendSnapshot> stream;
  std::unique_ptr<DiskPart> disk;

  bool mismatch = false;
  bool full = false;
  bool overflow = false;

  void encode(const WriteData &parent, Span<ID *> ids, std::atomic<uint64_t> *remaining = nullptr)
  {
    count = ids.size();
    off_main = !BLI_thread_is_main();
    try {
      WriteData wd{};
      wd.sdna = parent.sdna;
      wd.stable_address_ids.sdna_pointers = parent.stable_address_ids.sdna_pointers;
      wd.filepath = parent.filepath;
      if (parent.ww->is_snapshot) {
        stream = std::make_unique<BlendSnapshot>();
        stream->scratch = true;
        stream->range_output = true;
        stream->remaining = remaining;
        stream->remap = std::make_unique<SnapshotRemap>();
        wd.ww = stream.get();
      }
      else {
        disk = std::make_unique<DiskPart>(parent);
        wd.ww = disk.get();
      }
      for (ID *id : ids) {
        const size_t first = disk ? disk->plan.requests.size() : 0;
        write_id(&wd, id);
        if (wd.validation_data.critical_error) {
          full = stream && stream->full;
          overflow = disk && disk->overflow;
          stream.reset();
          disk.reset();
          return;
        }
        if (disk) {
          DiskTokens &plan = disk->plan;
          plan.starts.push_back({first, wd.stable_address_ids.next_id_hint});
        }
      }
      /* Independent of requested lengths and of the optional serial oracle.
       * Count only actual stored spans, including borrowed geometry. */
      uint64_t left = wd.ww->requested;
      auto consume = [&](size_t bytes) {
        if (bytes > left) {
          mismatch = true;
          return;
        }
        left -= bytes;
      };
      if (disk) {
        uint64_t stored = disk->data.size();
        for (const auto &call : disk->calls) {
          consume(call.size);
          if (!call.array) {
            if (call.size > stored) {
              mismatch = true;
              break;
            }
            stored -= call.size;
          }
        }
        mismatch |= stored != 0;
      }
      else {
        for (const auto &chunk : stream->chunks) {
          consume(chunk.size);
        }
      }
      mismatch |= left != 0;
    }
    catch (const std::bad_alloc &) {
      stream.reset();
      disk.reset();
    }
  }
};

/* The serial oracle runs only pure callbacks. Comparing the complete input
 * stream AND the relocation plan proves equality after deterministic remap,
 * including cross-range references. Never run save handlers or edit flushes twice. */
static bool identical(const BlendSnapshot &a, const BlendSnapshot &b)
{
  if (a.remap->headers != b.remap->headers || a.chunks.size() != b.chunks.size()) {
    return false;
  }
  for (size_t i = 0; i < a.chunks.size(); ++i) {
    const auto &x = a.chunks[i];
    const auto &y = b.chunks[i];
    if (x.size != y.size || x.owner.get() != y.owner.get() ||
        (x.data != y.data && memcmp(x.data, y.data, x.size)))
    {
      return false;
    }
  }
  return true;
}

static void local_ids(WriteData &wd, const Vector<ID *> &ids)
{
  const bool snapshot = wd.ww->is_snapshot;
  const bool verify = undo_encode::enabled("MIXAR_SNAPSHOT_VERIFY");
  const bool profile = verify || undo_encode::enabled("MIXAR_SNAPSHOT_PROFILE");
  const double start = BLI_time_now_seconds();
  double parallel = 0, join = 0;
  int64_t encoded = 0, off_main = 0, mismatches = 0, fallback = 0;
  int64_t objects = 0, meshes = 0, collections = 0, overflow = 0;
  double replay = 0;
  int64_t serial_meshes = 0, serial_objects = 0;
  auto serial = [&](ID *id) {
    if (profile) {
      serial_meshes += id->id_type() == ID_ME;
      serial_objects += id->id_type() == ID_OB;
    }
    write_id(&wd, id);
  };
  auto run = [&](const int64_t first, const int64_t count) {
    if (wd.validation_data.critical_error) {
      return;
    }
    const double begin = BLI_time_now_seconds();
    /* Dispatch indices of fixed ranges. Task scheduling may split at any
     * index, but allocation, destruction and join visit only range slots. */
    constexpr int64_t grain = write_ranges::grain;
    const int64_t slots = (count + grain - 1) / grain;
    Array<Part> results(slots);
    std::atomic<uint64_t> remaining{0};
    std::atomic<uint64_t> *limit = nullptr;
    if (snapshot) {
      const uint64_t live = BlendSnapshot::resident.load();
      if (live > static_cast<BlendSnapshot *>(wd.ww)->charged) {
        remaining.store(live < BlendSnapshot::overlap_limit ? BlendSnapshot::overlap_limit - live : 0);
        limit = &remaining;
      }
    }
    threading::isolate_task([&]() {
      threading::parallel_for(IndexRange(slots), 1, [&](const IndexRange range) {
        for (int64_t j = range.start(); j < range.start() + range.size(); ++j) {
          const int64_t i = j * grain;
          results[j].encode(wd, ids.as_span().slice(first + i, std::min(grain, count - i)), limit);
        }
      });
    });
    const double joined = BLI_time_now_seconds();
    parallel += joined - begin;
    /* A verification-only shadow follows the unmodified serial address
     * allocator over the same prefix. Never clone the map in production. */
    WriteData shadow{};
    bool synced = false;
    uint64_t serial_ordinal = 0;
    for (int64_t j = 0; j < slots; ++j) {
      Part &part = results[j];
      const Span<ID *> input = ids.as_span().slice(first + j * grain, part.count);
      if (part.mismatch) {
        fprintf(stderr, "Snapshot range byte count mismatch first_uid=%u\n", input[0]->session_uid);
        wd.validation_data.critical_error = true;
        return;
      }
      if (part.full) {
        static_cast<BlendSnapshot *>(wd.ww)->full = true;
        wd.validation_data.critical_error = true;
        return;
      }
      if (!part.stream && !part.disk) {
        const double before = BLI_time_now_seconds();
        for (ID *id : input) {
          if (profile) {
            objects += id->id_type() == ID_OB;
            meshes += id->id_type() == ID_ME;
            collections += id->id_type() == ID_GR;
          }
          serial(id);
        }
        replay += BLI_time_now_seconds() - before;
        overflow += part.overflow ? input.size() : 0;
        synced = false;
        fallback += input.size();
        continue;
      }
      bool equal = true;
      if (snapshot) {
        if (verify) {
          Part reference;
          reference.encode(wd, input);
          equal = reference.stream && identical(*part.stream, *reference.stream);
        }
        if (equal && !static_cast<BlendSnapshot *>(wd.ww)->adopt(*part.stream)) {
          wd.validation_data.critical_error = true;
          return;
        }
      }
      else {
        if (verify && !synced) {
          shadow.sdna = wd.sdna;
          shadow.filepath = wd.filepath;
          shadow.stable_address_ids = wd.stable_address_ids;
          synced = true;
        }
        equal = part.disk->resolve(wd);
        if (verify) {
          DiskPart reference(wd, true);
          reference.mesh_keys.serial_ordinal = &serial_ordinal;
          shadow.ww = &reference;
          for (ID *id : input) {
            write_id(&shadow, id);
          }
          equal &= !shadow.validation_data.critical_error && reference.data == part.disk->data &&
                   reference.calls == part.disk->calls &&
                   shadow.stable_address_ids.next_id_hint == wd.stable_address_ids.next_id_hint;
          shadow.ww = nullptr;
        }
        if (equal) {
          part.disk->publish(wd);
        }
      }
      if (!equal) {
        ++mismatches;
        fprintf(stderr, "MIXAR_SNAPSHOT_VERIFY mismatch first_uid=%u\n", input[0]->session_uid);
        wd.validation_data.critical_error = true;
        return;
      }
      encoded += part.count;
      off_main += part.off_main ? part.count : 0;
    }
    join += BLI_time_now_seconds() - joined;
  };

  /* Serial boundaries also separate tasks from callbacks that can mutate
   * sub-data. Never speculate across such an ID. */
  auto batch = [&](const int64_t first, const int64_t count) {
    int64_t i = first;
    const int64_t end = first + count;
    while (i < end) {
      const int64_t begin = i;
      while (i < end && eligible(*ids[i])) {
        ++i;
      }
      if (i - begin >= write_ranges::minimum_run) {
        run(begin, i - begin);
      }
      else {
        for (int64_t j = begin; j < i; ++j) {
          serial(ids[j]);
        }
      }
      if (i < end) {
        serial(ids[i++]);
      }
    }
  };
  if ((!snapshot && !wd.ww->user_save) || ids.size() < write_ranges::minimum_file ||
      wd.debug_dst || !BLI_thread_is_main() ||
      BLI_task_scheduler_num_threads() < 2 || sizeof(void *) != 8 ||
      !SYSTEM_SUPPORTS_WRITING_FILE_VERSION_1 ||
      USER_DEVELOPER_TOOL_TEST(&U, write_legacy_blend_file_format) || (snapshot && !wd.ww->remap))
  {
    for (ID *id : ids) {
      serial(id);
    }
  }
  else {
    DNA_struct_find_with_alias(wd.sdna, "Attribute");
    try {
      write_ranges::ordered(ids, batch, serial);
    }
    catch (const std::bad_alloc &) {
      wd.validation_data.critical_error = true;
    }
  }
  if (profile) {
    fprintf(stderr,
            "MIXAR_SNAPSHOT_%s kind=%s ids=%lld encoded=%lld off_main=%lld fallback=%lld "
            "serial_OB=%lld serial_ME=%lld fallback_OB=%lld fallback_ME=%lld fallback_GR=%lld overflow=%lld "
            "mismatches=%lld parallel_ms=%.2f join_ms=%.2f replay_ms=%.2f total_ms=%.2f\n",
            verify ? "VERIFY" : "PROFILE", snapshot ? "snapshot" : "save",
            static_cast<long long>(ids.size()), static_cast<long long>(encoded),
            static_cast<long long>(off_main), static_cast<long long>(fallback),
            static_cast<long long>(serial_objects), static_cast<long long>(serial_meshes),
            static_cast<long long>(objects), static_cast<long long>(meshes),
            static_cast<long long>(collections), static_cast<long long>(overflow),
            static_cast<long long>(mismatches), parallel * 1000, (join - replay) * 1000,
            replay * 1000,
            (BLI_time_now_seconds() - start) * 1000);
  }
}

}  // namespace disk_encode
