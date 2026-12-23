/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* File offsets and the underlying FileReader belong exclusively to the caller.
 * The caller publishes complete inputs, consumes outputs and owns all buffers.
 * A worker owns a slot from Queued -> Running until it publishes Ready. */
class ZstdAhead {
  static constexpr int depth = 4;
  static constexpr size_t limit = 2 << 20;
  enum State { Empty, Queued, Running, Ready };
  struct Slot {
    int frame = -1;
    State state = Empty;
    char *input = nullptr;
    char *output = nullptr;
    size_t compressed, bytes;
    bool ok;
    ~Slot()
    {
      MEM_SAFE_DELETE(input);
      MEM_SAFE_DELETE(output);
    }
  };
  Slot slots_[depth];
  std::thread threads_[2];
  std::mutex mutex_;
  std::condition_variable changed_;
  bool stop_ = false;
  bool disabled_ = false;

  Slot *next_locked()
  {
    Slot *next = nullptr;
    for (Slot &s : slots_) {
      if (s.state == Queued && (!next || s.frame < next->frame)) {
        next = &s;
      }
    }
    return next;
  }

  void run()
  {
    ZSTD_DCtx *ctx = ZSTD_createDCtx();
    std::unique_lock lock(mutex_);
    for (;;) {
      changed_.wait(lock, [&] { return stop_ || next_locked(); });
      if (stop_) {
        break;
      }
      Slot &s = *next_locked();
      s.state = Running;
      lock.unlock();
      const size_t n = ctx ? ZSTD_decompressDCtx(ctx, s.output, s.bytes, s.input, s.compressed) : 0;
      lock.lock();
      s.ok = !ZSTD_isError(n) && n == s.bytes;
      s.state = Ready;
      changed_.notify_all();
    }
    lock.unlock();
    ZSTD_freeDCtx(ctx);
  }

 public:
  ZstdAhead()
  {
    try {
      for (std::thread &t : threads_) {
        t = std::thread([this] { run(); });
      }
    }
    catch (const std::system_error &) {
      /* A partial pool can still make progress. Never wait on an empty pool. */
      disabled_ = !threads_[0].joinable();
    }
  }

  ~ZstdAhead()
  {
    {
      std::lock_guard lock(mutex_);
      stop_ = true;
    }
    changed_.notify_all();
    for (std::thread &t : threads_) {
      if (t.joinable()) {
        t.join();
      }
    }
  }

  /* Only the caller changes frame numbers. Even a backward seek can reuse a
   * result because a slot names an absolute frame in this reader. */
  bool contains(int frame) const
  {
    return slots_[frame % depth].frame == frame;
  }

  char *take(int frame)
  {
    if (!contains(frame)) {
      return nullptr;
    }
    mixar_open::Timer wait(mixar_open::AheadWait);
    std::unique_lock lock(mutex_);
    Slot &s = slots_[frame % depth];
    changed_.wait(lock, [&] { return s.state == Ready; });
    s.frame = -1;
    s.state = Empty;
    if (!s.ok) {
      /* Preserve the normal decoder's error and short-read behavior. */
      disabled_ = true;
      return nullptr;
    }
    char *data = s.output;
    s.output = nullptr;
    return data;
  }

  void fill(ZstdReader &reader, int first)
  {
    if (disabled_) {
      return;
    }
    mixar_open::Timer input(mixar_open::AheadInput);
    for (int i = first; i < first + depth && i < reader.seek.frames_num; ++i) {
      if (contains(i)) {
        continue;
      }
      const size_t *c = reader.seek.compressed_ofs, *u = reader.seek.uncompressed_ofs;
      const size_t compressed = c[i + 1] - c[i], bytes = u[i + 1] - u[i];
      if (!compressed || !bytes || compressed > limit || bytes > limit) {
        break;
      }
      Slot &s = slots_[i % depth];
      {
        std::lock_guard lock(mutex_);
        if (s.state == Running) {
          /* A seek overtook an old job. Never block to speculate. */
          break;
        }
        s.state = Empty;
        s.frame = -1;
      }
      MEM_SAFE_DELETE(s.output);
      if (!s.input) {
        s.input = MEM_new_array_uninitialized<char>(limit, __func__);
      }
      FileReader *base = reader.base;
      if (!s.input || base->seek(base, c[i], SEEK_SET) < 0 ||
          base->read(base, s.input, compressed) != int64_t(compressed))
      {
        disabled_ = true;
        return;
      }
      s.output = MEM_new_array_uninitialized<char>(bytes, __func__);
      if (!s.output) {
        disabled_ = true;
        return;
      }
      s.compressed = compressed;
      s.bytes = bytes;
      {
        std::lock_guard lock(mutex_);
        s.frame = i;
        s.state = Queued;
      }
      changed_.notify_all();
    }
  }
};
