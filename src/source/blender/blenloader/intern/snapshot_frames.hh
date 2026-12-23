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
  bool stop = false, retire_quiet = false;
  std::vector<std::thread> threads;

  static void quiet_priority()
  {
#ifdef WIN32
    SetThreadPriority(GetCurrentThread(), THREAD_MODE_BACKGROUND_BEGIN);
#elif defined(__APPLE__)
    pthread_set_qos_class_self_np(QOS_CLASS_UTILITY, 0);
#elif defined(__linux__)
    /* Only private, short-lived workers. Linux nice cannot always be undone. */
    setpriority(PRIO_PROCESS, 0, 10);
#endif
  }

  void shutdown()
  {
    {
      std::lock_guard lock(mutex);
      stop = true;
    }
    changed.notify_all();
  }

  void run(const bool quiet)
  {
    if (quiet) {
      quiet_priority();
    }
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
        return stop || (quiet && retire_quiet) || next == frames.size() ||
               next < written + window;
      });
      if (stop || (quiet && retire_quiet) || next == frames.size() || cancel.load()) {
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

  void expand(size_t count, bool quiet)
  {
    /* Linux nice cannot be reset reliably. Hand off to fresh normal-priority
     * workers even on two-core systems. Already claimed frames always finish. */
    const size_t old = threads.size();
    {
      std::lock_guard lock(mutex);
      count = std::min(count, frames.size() - next);
    }
    while (threads.size() - old < count) {
      try {
        threads.emplace_back([this, quiet]() {
          try {
            run(quiet);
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
      const size_t started = threads.size() - old;
      retire_quiet = old && started == count;
      window = std::max<size_t>(2, (retire_quiet ? started : threads.size()) * 2);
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
    const size_t cores = std::max(1u, std::thread::hardware_concurrency());
    bool urgent = waiting.load();
    expand(urgent ? cores : std::min<size_t>(cores, 2), !urgent);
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
            expand(cores, false);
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
