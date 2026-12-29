/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Preserve the exact order of mywrite calls. Pack small structs into uninitialized slabs.
 * Borrow only exact packed payloads and unexposed decoded numeric arrays, never a
 * BHead, address-remapping scratch, generated arrays or nested custom-data pointers.
 * Previously exposed arrays and COW clones have no eligible decode marker. */
class BlendSnapshot final : public WriteWrap {
 public:
  static constexpr size_t frame_size = 1 << 18;
  static constexpr size_t compression_size = 1 << 20;

  struct Chunk {
    ImplicitSharingPtr<> owner;
    const char *data = nullptr;
    size_t size = 0;
  };
  std::vector<Chunk> chunks;
  struct Slab {
    std::unique_ptr<char[]> data;
    size_t last_chunk;
  };
  std::vector<Slab> slabs;

  /* Admission is serialized on the UI thread. Workers can only give bytes back.
   * Charge full pinned payloads too: edits may force COW at any time. One file
   * larger than the overlap budget may run alone, never starve its recovery. */
  static constexpr uint64_t overlap_limit = uint64_t(4) << 30;
  static inline std::atomic<uint64_t> resident{0};
  static inline uint64_t previous_size = 0;
  uint64_t charged = 0;
  bool full = false;
  bool scratch = false;
  /* Sum of outstanding speculative ranges may use at most the remaining
   * overlap budget. The only capture in flight already owns its whole output. */
  std::atomic<uint64_t> *remaining = nullptr;

  static bool room()
  {
    const uint64_t live = resident.load();
    return !live || (live < overlap_limit && previous_size <= overlap_limit - live);
  }

  bool charge(size_t bytes)
  {
    if (scratch) {
      if (remaining) {
        uint64_t available = remaining->load();
        do {
          if (bytes > available) {
            full = true;
            return false;
          }
        } while (!remaining->compare_exchange_weak(available, available - bytes));
      }
      charged += bytes;
      return true;
    }
    const uint64_t live = resident.load();
    if (live != charged && (live >= overlap_limit || bytes > overlap_limit - live)) {
      full = true;
      return false;
    }
    resident.fetch_add(bytes);
    charged += bytes;
    return true;
  }

  void refund(size_t bytes)
  {
    resident.fetch_sub(bytes);
    charged -= bytes;
  }

  ~BlendSnapshot()
  {
    segments.clear();
    chunks.clear();
    slabs.clear();
    if (!scratch) {
      refund(charged);
    }
  }
  size_t used = frame_size;
  size_t copied = 0;
  size_t pinned = 0;
  size_t geometry = 0;
  int64_t captured_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
                            std::chrono::system_clock::now().time_since_epoch())
                            .count();

  BlendSnapshot()
  {
    is_snapshot = true;
    use_buf = false;
  }

  /* Ranges and serial intervals stay separate until the worker starts.
   * Moving the vectors costs O(1) per interval, including all relocations. */
  struct Segment {
    std::vector<Chunk> chunks;
    std::vector<Slab> slabs;
    std::vector<uint64_t> headers;
    size_t extent;
  };
  std::vector<Segment> segments;

  void seal(BlendSnapshot &part)
  {
    if (!part.chunks.empty()) {
      segments.push_back({std::move(part.chunks), std::move(part.slabs),
                          std::move(part.remap->headers), part.remap->copied});
      part.remap->copied = 0;
      part.used = frame_size;
    }
  }

  bool adopt(BlendSnapshot &part)
  {
    if (!charge(part.charged)) {
      return false;
    }
    seal(*this);
    seal(part);
    copied += part.copied;
    pinned += part.pinned;
    geometry += part.geometry;
    return true;
  }

  /* No byte copy. Header offsets exclude borrowed data, and gaps between
   * the logical slabs never reach the compressor. */
  bool flatten(const std::atomic<bool> *cancel = nullptr)
  {
    if (segments.empty()) {
      return true;
    }
    seal(*this);
    size_t nc = 0, ns = 0, nh = 0;
    for (const Segment &part : segments) {
      nc += part.chunks.size();
      ns += part.slabs.size();
      nh += part.headers.size();
    }
    chunks.reserve(nc);
    slabs.reserve(ns);
    remap->headers.reserve(nh);
    for (Segment &part : segments) {
      if (cancel && cancel->load()) {
        return false;
      }
      const size_t base = slabs.size() * frame_size;
      for (uint64_t header : part.headers) {
        remap->headers.push_back(base + header);
      }
      remap->copied = base + part.extent;
      for (Slab &slab : part.slabs) {
        slab.last_chunk += chunks.size();
        slabs.push_back(std::move(slab));
      }
      for (Chunk &chunk : part.chunks) {
        chunks.push_back(std::move(chunk));
      }
    }
    segments.clear();
    return true;
  }

  bool open(const char * /*filepath*/) override
  {
    return true;
  }
  bool close() override
  {
    return true;
  }

  bool write(const void *buf, size_t len) override
  {
    try {
      const char *src = static_cast<const char *>(buf);
      if ((packed_id || numeric_array) && buf == packed_data && len == packed_size &&
          packed_owner && len >= 16384)
      {
        if (!charge(len)) {
          return false;
        }
        Chunk &chunk = chunks.emplace_back();
        packed_owner->add_user();
        chunk.owner = ImplicitSharingPtr<>(packed_owner);
        chunk.data = src;
        chunk.size = len;
        pinned += len;
        geometry += numeric_array ? len : 0;
        return true;
      }
      if (remap) {
        remap->copied += len;
      }
      copied += len;
      while (len) {
        if (used == frame_size) {
          if (!charge(frame_size)) {
            return false;
          }
          slabs.push_back({std::unique_ptr<char[]>(new char[frame_size]), 0});
          used = 0;
        }
        if (used == 0 || chunks.back().owner) {
          chunks.emplace_back().data = slabs.back().data.get() + used;
        }
        slabs.back().last_chunk = chunks.size() - 1;
        Chunk &chunk = chunks.back();
        const size_t count = std::min(len, frame_size - used);
        memcpy(slabs.back().data.get() + used, src, count);
        used += count;
        chunk.size += count;
        src += count;
        len -= count;
      }
      return true;
    }
    catch (const std::bad_alloc &) {
      /* Finish the normal traversal and its cleanup with critical_error set. */
      return false;
    }
  }
};

