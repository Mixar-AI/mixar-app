/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Private to write_snapshot.hh. No Blender tasks, context, Main or Python.
 * The coordinator owns file order and lifetime. Each worker sees immutable
 * chunk spans and writes one private compressed frame per slot. */
class SnapshotFrames {
  using Chunk = BlendSnapshot::Chunk;
  static constexpr size_t capacity = BlendSnapshot::compression_size;
  struct Frame {
    size_t first, offset, end, size;
    std::unique_ptr<char[]> bytes;
    size_t compressed = 0;
    bool ready = false;
  };
  std::vector<Frame> frames;
  BlendSnapshot &stream;
  const std::atomic<bool> &cancel;
  const std::atomic<bool> &waiting;
  std::mutex mutex;
  std::condition_variable changed;
  size_t next = 0, written = 0, window = 4;
  bool stop = false;
  std::vector<std::thread> threads;

  void shutdown()
  {
    {
      std::lock_guard lock(mutex);
      stop = true;
    }
    changed.notify_all();
  }

  void run()
  {
    std::unique_ptr<ZSTD_CCtx, decltype(&ZSTD_freeCCtx)> ctx(ZSTD_createCCtx(), ZSTD_freeCCtx);
    if (!ctx) {
      shutdown();
      return;
    }
    std::unique_ptr<char[]> scratch;
    const size_t bound = ZSTD_compressBound(capacity);
    for (;;) {
      std::unique_lock lock(mutex);
      changed.wait(lock, [&]() {
        return stop || next == frames.size() || next < written + window;
      });
      if (stop || next == frames.size() || cancel.load()) {
        return;
      }
      Frame &f = frames[next++];
      lock.unlock();

      const char *input = stream.chunks[f.first].data + f.offset;
      if (stream.chunks[f.first].size - f.offset < f.size) {
        if (!scratch) {
          scratch.reset(new char[capacity]);
        }
        size_t done = 0;
        for (size_t i = f.first; done < f.size; ++i) {
          const Chunk &chunk = stream.chunks[i];
          const size_t begin = i == f.first ? f.offset : 0;
          const size_t n = std::min(f.size - done, chunk.size - begin);
          memcpy(scratch.get() + done, chunk.data + begin, n);
          done += n;
        }
        input = scratch.get();
      }
      f.bytes.reset(new char[bound]);
      f.compressed = ZSTD_compressCCtx(
          ctx.get(), f.bytes.get(), bound, input, f.size, ZSTD_COMPRESSION_LEVEL);
      if (ZSTD_isError(f.compressed) || f.compressed > UINT32_MAX) {
        shutdown();
        return;
      }
      lock.lock();
      f.ready = true;
      lock.unlock();
      changed.notify_all();
    }
  }

  /* Limit unattended work by concurrency alone. Every claimant may be on
   * the critical path for ordered output, allocator access or a cancel join.
   * Keep all of them at normal priority, including before their first claim. */
  void expand(const size_t target)
  {
    size_t count;
    {
      std::lock_guard lock(mutex);
      count = std::min(target, threads.size() + (frames.size() - next));
    }
    while (threads.size() < count && !cancel.load()) {
      try {
        threads.emplace_back([this]() {
          try {
            run();
          }
          catch (...) {
            shutdown();
          }
        });
      }
      catch (const std::system_error &) {
        break; /* Use the workers already started. */
      }
    }
    {
      std::lock_guard lock(mutex);
      window = std::max<size_t>(2, threads.size() * 2);
    }
    changed.notify_all();
  }

 public:
  SnapshotFrames(BlendSnapshot &snapshot,
                 const std::atomic<bool> &cancelled,
                 const std::atomic<bool> &urgent)
      : stream(snapshot), cancel(cancelled), waiting(urgent)
  {
    /* Only record indices. A chunk spanning two frames is released by the
     * coordinator after the latter frame, even on out-of-order completion. */
    size_t i = 0, offset = 0;
    while (i < stream.chunks.size()) {
      Frame f{i, offset, 0, 0, nullptr};
      while (f.size < capacity && i < stream.chunks.size()) {
        const size_t size = stream.chunks[i].size;
        const size_t n = std::min(capacity - f.size, size - offset);
        offset += n;
        f.size += n;
        if (offset == size) {
          ++i;
          offset = 0;
        }
      }
      f.end = i;
      frames.push_back(std::move(f));
    }
  }

  ~SnapshotFrames()
  {
    shutdown();
    for (std::thread &thread : threads) {
      thread.join();
    }
  }

  template<typename Emit> bool write(Emit emit)
  {
    if (frames.empty() || frames.size() > (INT_MAX - 17) / 8 || cancel.load()) {
      return false;
    }
#ifdef __linux__
    const size_t cores = size_t(BLI_system_thread_count());
#else
    const size_t cores = std::max(1u, std::thread::hardware_concurrency());
#endif
    bool urgent = waiting.load();
    expand(urgent ? cores : std::min<size_t>(cores, 2));
    if (threads.empty()) {
      return false;
    }
    std::vector<uint32_t> table = {0x184D2A5E, uint32_t(frames.size() * 8 + 9)};
    table.reserve(frames.size() * 2 + 3);
    size_t chunk = 0, slab = 0;
    for (Frame &f : frames) {
      {
        std::unique_lock lock(mutex);
        /* The waiter only sets an atomic. Bound promotion latency even if
         * the next frame is incompressible or cancellation precedes claim. */
        while (!stop && !cancel.load()) {
          if (!urgent && waiting.load()) {
            urgent = true;
            lock.unlock();
            expand(cores);
            lock.lock();
          }
          if (f.ready) {
            break;
          }
          changed.wait_for(lock, std::chrono::milliseconds(1));
        }
        if (stop || cancel.load()) {
          return false;
        }
      }
      if (!emit(f.bytes.get(), f.compressed)) {
        return false;
      }
      f.bytes.reset();
      table.push_back(uint32_t(f.compressed));
      table.push_back(uint32_t(f.size));
      while (chunk < f.end) {
        Chunk &c = stream.chunks[chunk];
        if (c.owner) {
          c.owner.reset();
          stream.refund(c.size);
        }
        else if (stream.slabs[slab].last_chunk == chunk) {
          stream.slabs[slab++].data.reset();
          stream.refund(BlendSnapshot::frame_size);
        }
        c.data = nullptr;
        ++chunk;
      }
      {
        std::lock_guard lock(mutex);
        ++written;
      }
      changed.notify_all();
    }
    static_assert(ENDIAN_ORDER == L_ENDIAN);
    table.push_back(uint32_t(frames.size()));
    const char flags = 0;
    const uint32_t magic = 0x8F92EAB1;
    return emit(table.data(), table.size() * 4) && emit(&flags, 1) && emit(&magic, 4);
  }
};
