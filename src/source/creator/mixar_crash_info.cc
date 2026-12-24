/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup creator
 *
 * See mixar_crash_info.h. Self-contained (system headers only) so the writer
 * can also be compiled into a small test program.
 */

#include "mixar_crash_info.h"

#include <cinttypes>
#include <cstdint>
#include <cstring>

#if defined(__has_include)
#  if __has_include("mixar_env_config.h")
#    include "mixar_env_config.h" /* MIXAR_APP_VERSION, MIXAR_GIT_SHA (generated). */
#  endif
#endif
#ifndef MIXAR_APP_VERSION
#  define MIXAR_APP_VERSION "unknown"
#endif
#ifndef MIXAR_GIT_SHA
#  define MIXAR_GIT_SHA "unknown"
#endif

#if defined(__APPLE__)
#  include <dlfcn.h>
#  include <execinfo.h>
#  include <mach-o/loader.h>
#elif defined(__linux__)
#  ifndef _GNU_SOURCE
#    define _GNU_SOURCE
#  endif
#  include <dlfcn.h>
#  include <elf.h>
#  include <execinfo.h>
#  include <link.h>
#elif defined(_WIN32)
#  include <windows.h>
#  if defined(_M_X64)
#    include <intrin.h>
#  endif
#endif

namespace {

constexpr int MAX_FRAMES = 64;
constexpr int MAX_IMAGES = 32;

struct CrashImage {
  uint64_t base;   /* Load address of the image (its first byte in memory). */
  uint64_t vmaddr; /* The image's own (link-time) address for `base`. */
  uint64_t size;
  char id[80];     /* Debug id, lower-case hex, "" when unknown. */
  char name[128];  /* File name only. */
};

const char *path_basename(const char *path)
{
  const char *name = path;
  for (const char *c = path; *c; c++) {
    if (*c == '/' || *c == '\\') {
      name = c + 1;
    }
  }
  return name;
}

void copy_name(char *dst, size_t dst_len, const char *path)
{
  if (path == nullptr) {
    dst[0] = '\0';
    return;
  }
  const char *name = path_basename(path);
  size_t len = strlen(name);
  if (len >= dst_len) {
    len = dst_len - 1;
  }
  memcpy(dst, name, len);
  dst[len] = '\0';
}

void hex_bytes(char *dst, size_t dst_len, const uint8_t *bytes, size_t count)
{
  static const char digits[] = "0123456789abcdef";
  size_t out = 0;
  for (size_t i = 0; i < count && out + 2 < dst_len; i++) {
    dst[out++] = digits[bytes[i] >> 4];
    dst[out++] = digits[bytes[i] & 0xf];
  }
  dst[out] = '\0';
}

const char *arch_name()
{
#if defined(__aarch64__) || defined(_M_ARM64)
  return "arm64";
#elif defined(__x86_64__) || defined(_M_X64)
  return "x86_64";
#else
  return "unknown";
#endif
}

#if defined(__APPLE__)

bool image_for_address(uint64_t address, CrashImage *r_image)
{
  Dl_info info;
  if (!dladdr(reinterpret_cast<const void *>(address), &info) || info.dli_fbase == nullptr) {
    return false;
  }
  const mach_header_64 *header = static_cast<const mach_header_64 *>(info.dli_fbase);
  if (header->magic != MH_MAGIC_64) {
    return false;
  }
  r_image->base = uint64_t(uintptr_t(info.dli_fbase));
  copy_name(r_image->name, sizeof(r_image->name), info.dli_fname);
  const load_command *command = reinterpret_cast<const load_command *>(header + 1);
  for (uint32_t i = 0; i < header->ncmds; i++) {
    if (command->cmd == LC_UUID) {
      const uuid_command *uuid = reinterpret_cast<const uuid_command *>(command);
      hex_bytes(r_image->id, sizeof(r_image->id), uuid->uuid, sizeof(uuid->uuid));
    }
    else if (command->cmd == LC_SEGMENT_64) {
      const segment_command_64 *segment = reinterpret_cast<const segment_command_64 *>(command);
      if (strncmp(segment->segname, "__TEXT", sizeof(segment->segname)) == 0) {
        r_image->vmaddr = segment->vmaddr;
        r_image->size = segment->vmsize;
      }
    }
    command = reinterpret_cast<const load_command *>(reinterpret_cast<const char *>(command) +
                                                     command->cmdsize);
  }
  return true;
}

int collect_frames(const void * /*os_info*/, uint64_t *r_frames)
{
  void *buffer[MAX_FRAMES];
  const int count = backtrace(buffer, MAX_FRAMES);
  for (int i = 0; i < count; i++) {
    r_frames[i] = uint64_t(uintptr_t(buffer[i]));
  }
  return count;
}

#elif defined(__linux__)

struct PhdrLookup {
  uint64_t address;
  CrashImage *image;
  bool found;
};

void elf_build_id(const dl_phdr_info *info, const ElfW(Phdr) *phdr, CrashImage *r_image)
{
  const char *note = reinterpret_cast<const char *>(info->dlpi_addr + phdr->p_vaddr);
  const char *end = note + phdr->p_memsz;
  while (note + sizeof(ElfW(Nhdr)) <= end) {
    const ElfW(Nhdr) *header = reinterpret_cast<const ElfW(Nhdr) *>(note);
    const char *name = note + sizeof(ElfW(Nhdr));
    const char *desc = name + ((header->n_namesz + 3) & ~3u);
    if (desc + header->n_descsz > end) {
      return;
    }
    if (header->n_type == NT_GNU_BUILD_ID && header->n_namesz == 4 && memcmp(name, "GNU", 4) == 0) {
      hex_bytes(r_image->id,
                sizeof(r_image->id),
                reinterpret_cast<const uint8_t *>(desc),
                header->n_descsz);
      return;
    }
    note = desc + ((header->n_descsz + 3) & ~3u);
  }
}

int phdr_callback(dl_phdr_info *info, size_t /*size*/, void *data)
{
  PhdrLookup *lookup = static_cast<PhdrLookup *>(data);
  bool hit = false;
  uint64_t end = 0;
  for (int i = 0; i < info->dlpi_phnum; i++) {
    const ElfW(Phdr) *phdr = &info->dlpi_phdr[i];
    if (phdr->p_type != PT_LOAD) {
      continue;
    }
    const uint64_t start = info->dlpi_addr + phdr->p_vaddr;
    if (lookup->address >= start && lookup->address < start + phdr->p_memsz) {
      hit = true;
    }
    if (phdr->p_vaddr + phdr->p_memsz > end) {
      end = phdr->p_vaddr + phdr->p_memsz;
    }
  }
  if (!hit) {
    return 0;
  }
  CrashImage *image = lookup->image;
  /* The image's own addresses are `address - dlpi_addr`. */
  image->base = info->dlpi_addr;
  image->vmaddr = 0;
  image->size = end;
  for (int i = 0; i < info->dlpi_phnum; i++) {
    if (info->dlpi_phdr[i].p_type == PT_NOTE) {
      elf_build_id(info, &info->dlpi_phdr[i], image);
      if (image->id[0]) {
        break;
      }
    }
  }
  lookup->found = true;
  return 1;
}

bool image_for_address(uint64_t address, CrashImage *r_image)
{
  PhdrLookup lookup = {address, r_image, false};
  dl_iterate_phdr(phdr_callback, &lookup);
  if (!lookup.found) {
    return false;
  }
  Dl_info info;
  if (dladdr(reinterpret_cast<const void *>(address), &info) && info.dli_fname) {
    copy_name(r_image->name, sizeof(r_image->name), info.dli_fname);
  }
  return true;
}

int collect_frames(const void * /*os_info*/, uint64_t *r_frames)
{
  void *buffer[MAX_FRAMES];
  const int count = backtrace(buffer, MAX_FRAMES);
  for (int i = 0; i < count; i++) {
    r_frames[i] = uint64_t(uintptr_t(buffer[i]));
  }
  return count;
}

#elif defined(_WIN32)

bool image_for_address(uint64_t address, CrashImage *r_image)
{
  HMODULE module = nullptr;
  if (!GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS |
                              GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                          reinterpret_cast<LPCSTR>(address),
                          &module))
  {
    return false;
  }
  const uint8_t *base = reinterpret_cast<const uint8_t *>(module);
  const IMAGE_DOS_HEADER *dos = reinterpret_cast<const IMAGE_DOS_HEADER *>(base);
  if (dos->e_magic != IMAGE_DOS_SIGNATURE) {
    return false;
  }
  const IMAGE_NT_HEADERS *nt = reinterpret_cast<const IMAGE_NT_HEADERS *>(base + dos->e_lfanew);
  if (nt->Signature != IMAGE_NT_SIGNATURE) {
    return false;
  }
  r_image->base = uint64_t(uintptr_t(base));
  r_image->vmaddr = uint64_t(nt->OptionalHeader.ImageBase);
  r_image->size = nt->OptionalHeader.SizeOfImage;
  char path[MAX_PATH];
  if (GetModuleFileNameA(module, path, MAX_PATH)) {
    copy_name(r_image->name, sizeof(r_image->name), path);
  }
  const IMAGE_DATA_DIRECTORY &directory =
      nt->OptionalHeader.DataDirectory[IMAGE_DIRECTORY_ENTRY_DEBUG];
  const IMAGE_DEBUG_DIRECTORY *entries = reinterpret_cast<const IMAGE_DEBUG_DIRECTORY *>(
      base + directory.VirtualAddress);
  const DWORD count = directory.Size / sizeof(IMAGE_DEBUG_DIRECTORY);
  for (DWORD i = 0; directory.VirtualAddress && i < count; i++) {
    if (entries[i].Type != IMAGE_DEBUG_TYPE_CODEVIEW || entries[i].AddressOfRawData == 0) {
      continue;
    }
    const uint8_t *codeview = base + entries[i].AddressOfRawData;
    if (memcmp(codeview, "RSDS", 4) != 0) {
      continue;
    }
    GUID guid;
    DWORD age;
    memcpy(&guid, codeview + 4, sizeof(guid));
    memcpy(&age, codeview + 20, sizeof(age));
    /* The symbol-server key: GUID fields as printed in a GUID string, then the age. */
    snprintf(r_image->id,
             sizeof(r_image->id),
             "%08lx%04x%04x%02x%02x%02x%02x%02x%02x%02x%02x%lx",
             (unsigned long)guid.Data1,
             guid.Data2,
             guid.Data3,
             guid.Data4[0],
             guid.Data4[1],
             guid.Data4[2],
             guid.Data4[3],
             guid.Data4[4],
             guid.Data4[5],
             guid.Data4[6],
             guid.Data4[7],
             (unsigned long)age);
    break;
  }
  return true;
}

/* Walk the faulting thread from the exception context with the x64 / ARM64
 * unwind tables. A corrupt stack can fault while unwinding: the walk stops
 * there and keeps what it has. */
int walk_context(CONTEXT context, uint64_t *r_frames)
{
  int count = 0;
  __try {
    while (count < MAX_FRAMES) {
#  if defined(_M_X64)
      const DWORD64 pc = context.Rip;
#  elif defined(_M_ARM64)
      const DWORD64 pc = context.Pc;
#  else
      const DWORD64 pc = 0;
#  endif
      if (pc == 0 || (count > 0 && r_frames[count - 1] == pc)) {
        break;
      }
      r_frames[count++] = pc;
      DWORD64 image_base = 0;
      PRUNTIME_FUNCTION function = RtlLookupFunctionEntry(pc, &image_base, nullptr);
      if (function == nullptr) {
        /* A leaf function: the return address is where the stack (x64) or
         * the link register (ARM64) says. */
#  if defined(_M_X64)
        context.Rip = *reinterpret_cast<const DWORD64 *>(context.Rsp);
        context.Rsp += 8;
#  elif defined(_M_ARM64)
        context.Pc = context.Lr;
#  endif
      }
      else {
        PVOID handler_data = nullptr;
        DWORD64 establisher_frame = 0;
        RtlVirtualUnwind(UNW_FLAG_NHANDLER,
                         image_base,
                         pc,
                         function,
                         &context,
                         &handler_data,
                         &establisher_frame,
                         nullptr);
      }
    }
  }
  __except (EXCEPTION_EXECUTE_HANDLER) {
  }
  return count;
}

int collect_frames(const void *os_info, uint64_t *r_frames)
{
  const EXCEPTION_POINTERS *exception = static_cast<const EXCEPTION_POINTERS *>(os_info);
  if (exception != nullptr && exception->ContextRecord != nullptr) {
    return walk_context(*exception->ContextRecord, r_frames);
  }
  void *buffer[MAX_FRAMES];
  const USHORT count = CaptureStackBackTrace(0, MAX_FRAMES, buffer, nullptr);
  for (USHORT i = 0; i < count; i++) {
    r_frames[i] = uint64_t(uintptr_t(buffer[i]));
  }
  return count;
}

#else

bool image_for_address(uint64_t /*address*/, CrashImage * /*r_image*/)
{
  return false;
}

int collect_frames(const void * /*os_info*/, uint64_t * /*r_frames*/)
{
  return 0;
}

#endif

int find_image(const CrashImage *images, int count, uint64_t address)
{
  for (int i = 0; i < count; i++) {
    if (address >= images[i].base && address < images[i].base + images[i].size) {
      return i;
    }
  }
  return -1;
}

void write_image(FILE *fp, const CrashImage &image)
{
  fprintf(fp,
          "image base=0x%" PRIx64 " vmaddr=0x%" PRIx64 " size=0x%" PRIx64 " id=%s name=%s\n",
          image.base,
          image.vmaddr,
          image.size,
          image.id[0] ? image.id : "-",
          image.name[0] ? image.name : "-");
}

#if defined(_WIN32) && defined(_M_X64)

/* -------------------------------------------------------------------- */
/** \name Process State (Windows x64)
 *
 * The stacks of the other threads are taken first thing in the crash handler
 * and written last. A thread is suspended only while its registers and stack
 * are copied: it may hold a lock (loader, heap, stdio) the handler needs, so
 * nothing else runs until it is resumed. The copy is what gets unwound, so a
 * thread that runs on meanwhile cannot change its own trace.
 * \{ */

constexpr int MAX_THREADS = 256;
constexpr int MAX_THREAD_FRAMES = 48;
constexpr int MAX_THREAD_IMAGES = 64;
constexpr size_t STACK_COPY_SIZE = 256 * 1024;
constexpr int CODE_BEFORE = 16;
constexpr int CODE_SIZE = 48;

struct ThreadStack {
  DWORD id;
  int frame_count;
  uint64_t frames[MAX_THREAD_FRAMES];
};

/* Static: the handler may run on a small or nearly full stack. */
ThreadStack g_threads[MAX_THREADS];
int g_thread_count = 0;
int g_thread_total = 0;
alignas(16) uint8_t g_stack_copy[STACK_COPY_SIZE];

struct StackCopy {
  DWORD64 low; /* Range of the thread's own stack that was copied. */
  DWORD64 size;
};

/* Point every register that refers to the thread's stack at the copy. */
void relocate_registers(CONTEXT &context, const StackCopy &stack)
{
  const DWORD64 copy = DWORD64(uintptr_t(g_stack_copy));
  DWORD64 *registers[] = {&context.Rsp,
                          &context.Rbp,
                          &context.Rbx,
                          &context.Rsi,
                          &context.Rdi,
                          &context.R12,
                          &context.R13,
                          &context.R14,
                          &context.R15};
  for (DWORD64 *value : registers) {
    if (*value >= stack.low && *value - stack.low < stack.size) {
      *value = copy + (*value - stack.low);
    }
  }
}

int walk_stack_copy(CONTEXT &context, const StackCopy &stack, uint64_t *r_frames)
{
  const DWORD64 copy = DWORD64(uintptr_t(g_stack_copy));
  int count = 0;
  __try {
    while (count < MAX_THREAD_FRAMES && context.Rip != 0) {
      const DWORD64 pc = context.Rip;
      r_frames[count++] = pc;
      relocate_registers(context, stack);
      if (context.Rsp < copy || context.Rsp + sizeof(DWORD64) > copy + stack.size) {
        break;
      }
      DWORD64 image_base = 0;
      PRUNTIME_FUNCTION function = RtlLookupFunctionEntry(pc, &image_base, nullptr);
      if (function == nullptr) {
        if (count > 1) {
          break; /* Only the innermost function can be a leaf. */
        }
        context.Rip = *reinterpret_cast<const DWORD64 *>(context.Rsp);
        context.Rsp += sizeof(DWORD64);
        continue;
      }
      PVOID handler_data = nullptr;
      DWORD64 establisher_frame = 0;
      RtlVirtualUnwind(UNW_FLAG_NHANDLER,
                       image_base,
                       pc,
                       function,
                       &context,
                       &handler_data,
                       &establisher_frame,
                       nullptr);
    }
  }
  __except (EXCEPTION_EXECUTE_HANDLER) {
  }
  return count;
}

/* Nothing here may allocate, lock or print: `thread` is suspended. */
bool copy_suspended_thread(HANDLE thread, CONTEXT &r_context, StackCopy &r_stack)
{
  __try {
    if (!GetThreadContext(thread, &r_context)) {
      return false;
    }
    MEMORY_BASIC_INFORMATION memory;
    const void *stack_pointer = reinterpret_cast<const void *>(r_context.Rsp);
    if (VirtualQuery(stack_pointer, &memory, sizeof(memory)) == 0 || memory.State != MEM_COMMIT) {
      return false;
    }
    const DWORD64 end = DWORD64(uintptr_t(memory.BaseAddress)) + memory.RegionSize;
    r_stack.low = r_context.Rsp & ~DWORD64(15);
    r_stack.size = end - r_stack.low;
    if (r_stack.size > STACK_COPY_SIZE) {
      r_stack.size = STACK_COPY_SIZE;
    }
    memcpy(g_stack_copy, reinterpret_cast<const void *>(r_stack.low), size_t(r_stack.size));
    return true;
  }
  __except (EXCEPTION_EXECUTE_HANDLER) {
    return false;
  }
}

/* Lists this process' threads only. A Toolhelp snapshot lists every thread of
 * the system, over 100 ms on a busy one: too late to see a race. Resolved at
 * startup, the handler must not wait for the loader lock. */
using NtGetNextThreadFn = LONG(NTAPI *)(HANDLE, HANDLE, ACCESS_MASK, ULONG, ULONG, PHANDLE);
const NtGetNextThreadFn g_next_thread = reinterpret_cast<NtGetNextThreadFn>(
    reinterpret_cast<void *>(GetProcAddress(GetModuleHandleA("ntdll.dll"), "NtGetNextThread")));

void capture_thread(HANDLE thread)
{
  ThreadStack &stack = g_threads[g_thread_count++];
  stack.id = GetThreadId(thread);
  stack.frame_count = 0;
  if (SuspendThread(thread) == DWORD(-1)) {
    return;
  }
  CONTEXT context = {};
  context.ContextFlags = CONTEXT_CONTROL | CONTEXT_INTEGER;
  StackCopy copy = {};
  const bool copied = copy_suspended_thread(thread, context, copy);
  ResumeThread(thread);
  if (copied) {
    stack.frame_count = walk_stack_copy(context, copy, stack.frames);
  }
}

void capture_threads()
{
  if (g_next_thread == nullptr) {
    return;
  }
  const ACCESS_MASK access = THREAD_SUSPEND_RESUME | THREAD_GET_CONTEXT |
                             THREAD_QUERY_INFORMATION;
  HANDLE thread = nullptr;
  HANDLE next = nullptr;
  while (g_next_thread(GetCurrentProcess(), thread, access, 0, 0, &next) >= 0) {
    if (thread != nullptr) {
      CloseHandle(thread);
    }
    thread = next;
    /* An ended thread is still listed while someone holds a handle to it. */
    DWORD exit_code = 0;
    if (GetThreadId(thread) == GetCurrentThreadId() ||
        (GetExitCodeThread(thread, &exit_code) && exit_code != STILL_ACTIVE))
    {
      continue;
    }
    g_thread_total++;
    if (g_thread_count < MAX_THREADS) {
      capture_thread(thread);
    }
  }
  if (thread != nullptr) {
    CloseHandle(thread);
  }
}

void write_cpu(FILE *fp)
{
  int info[4] = {};
  char name[49] = {};
  __cpuid(info, 0x80000000);
  if (unsigned(info[0]) >= 0x80000004u) {
    for (int i = 0; i < 3; i++) {
      __cpuid(info, 0x80000002 + i);
      memcpy(name + i * 16, info, 16);
    }
  }
  const char *start = name;
  while (*start == ' ') {
    start++;
  }
  __cpuid(info, 1);
  const unsigned eax = unsigned(info[0]);
  const unsigned base_family = (eax >> 8) & 0xf;
  const unsigned family = base_family + (base_family == 0xf ? (eax >> 20) & 0xff : 0);
  unsigned model = (eax >> 4) & 0xf;
  if (base_family == 0x6 || base_family == 0xf) {
    model |= ((eax >> 16) & 0xf) << 4;
  }
  fprintf(fp, "cpu_model %s\n", start[0] ? start : "unknown");
  fprintf(fp,
          "cpu family=%u model=%u stepping=%u logical=%lu\n",
          family,
          model,
          eax & 0xf,
          (unsigned long)GetActiveProcessorCount(ALL_PROCESSOR_GROUPS));
}

void write_registers(FILE *fp, const CONTEXT &c)
{
  const struct {
    const char *name;
    DWORD64 value;
  } registers[] = {
      {"rip", c.Rip}, {"rsp", c.Rsp}, {"rbp", c.Rbp}, {"rax", c.Rax}, {"rbx", c.Rbx},
      {"rcx", c.Rcx}, {"rdx", c.Rdx}, {"rsi", c.Rsi}, {"rdi", c.Rdi}, {"r8", c.R8},
      {"r9", c.R9},   {"r10", c.R10}, {"r11", c.R11}, {"r12", c.R12}, {"r13", c.R13},
      {"r14", c.R14}, {"r15", c.R15}, {"eflags", c.EFlags},
  };
  for (const auto &item : registers) {
    fprintf(fp, "register %s 0x%016" PRIx64 "\n", item.name, uint64_t(item.value));
  }
}

/* The other threads still run: one can unload the library while its headers
 * are read. That must cost this image only. */
bool image_for_running_address(uint64_t address, CrashImage *r_image)
{
  __try {
    if (image_for_address(address, r_image)) {
      return true;
    }
  }
  __except (EXCEPTION_EXECUTE_HANDLER) {
  }
  memset(r_image, 0, sizeof(*r_image));
  return false;
}

/* The machine code around the faulting instruction as it is in memory, to
 * compare with the shipped binary. Only from a loaded image, never data. */
void write_code(FILE *fp, const DWORD64 pc)
{
  CrashImage image = {};
  if (!image_for_running_address(pc, &image) || pc < image.base + CODE_BEFORE ||
      pc - CODE_BEFORE + CODE_SIZE > image.base + image.size)
  {
    return;
  }
  uint8_t bytes[CODE_SIZE];
  SIZE_T read = 0;
  const DWORD64 start = pc - CODE_BEFORE;
  if (!ReadProcessMemory(GetCurrentProcess(),
                         reinterpret_cast<const void *>(start),
                         bytes,
                         sizeof(bytes),
                         &read) ||
      read != sizeof(bytes))
  {
    return;
  }
  char hex[CODE_SIZE * 2 + 2];
  hex_bytes(hex, sizeof(hex), bytes, sizeof(bytes));
  fprintf(fp, "code 0x%016" PRIx64 " %s\n", uint64_t(start), hex);
}

bool same_stack(const ThreadStack &a, const ThreadStack &b)
{
  return a.frame_count == b.frame_count &&
         memcmp(a.frames, b.frames, size_t(a.frame_count) * sizeof(a.frames[0])) == 0;
}

void write_threads(FILE *fp)
{
  static CrashImage images[MAX_THREAD_IMAGES];
  int image_count = 0;
  for (int i = 0; i < g_thread_count; i++) {
    for (int j = 0; j < g_threads[i].frame_count && image_count < MAX_THREAD_IMAGES; j++) {
      const uint64_t address = g_threads[i].frames[j];
      if (find_image(images, image_count, address) == -1 &&
          image_for_running_address(address, &images[image_count]))
      {
        write_image(fp, images[image_count]);
        image_count++;
      }
    }
  }
  fprintf(fp, "threads captured=%d total=%d\n", g_thread_count, g_thread_total);
  static bool written[MAX_THREADS];
  for (int i = 0; i < g_thread_count; i++) {
    if (written[i]) {
      continue;
    }
    /* Idle pool threads share one stack: print it once. */
    fprintf(fp, "thread %lu", (unsigned long)g_threads[i].id);
    for (int j = i + 1; j < g_thread_count; j++) {
      if (!written[j] && same_stack(g_threads[i], g_threads[j])) {
        written[j] = true;
        fprintf(fp, " %lu", (unsigned long)g_threads[j].id);
      }
    }
    fputs("\n", fp);
    for (int j = 0; j < g_threads[i].frame_count; j++) {
      fprintf(fp, "pc %d 0x%016" PRIx64 "\n", j, g_threads[i].frames[j]);
    }
  }
}

void write_process_state(FILE *fp, const EXCEPTION_POINTERS *exception)
{
  __try {
    fputs("\n# mixar process state v1\n", fp);
    write_cpu(fp);
    fprintf(fp, "crashed_thread %lu\n", (unsigned long)GetCurrentThreadId());
    if (exception != nullptr && exception->ContextRecord != nullptr) {
      write_registers(fp, *exception->ContextRecord);
      write_code(fp, exception->ContextRecord->Rip);
    }
    write_threads(fp);
    fputs("\n", fp);
  }
  __except (EXCEPTION_EXECUTE_HANDLER) {
  }
}

/** \} */

#endif /* _WIN32 && _M_X64 */

}  // namespace

void mixar_crash_state_capture()
{
#if defined(_WIN32) && defined(_M_X64)
  capture_threads();
#endif
}

void mixar_crash_state_write(FILE *fp, const void *os_info)
{
#if defined(_WIN32) && defined(_M_X64)
  fflush(fp); /* Keep what is already written, whatever happens below. */
  write_process_state(fp, static_cast<const EXCEPTION_POINTERS *>(os_info));
#else
  (void)fp;
  (void)os_info;
#endif
}

void mixar_crash_info_write(FILE *fp, const void *os_info)
{
  uint64_t frames[MAX_FRAMES];
  const int frame_count = collect_frames(os_info, frames);

  CrashImage images[MAX_IMAGES];
  memset(images, 0, sizeof(images));
  int image_count = 0;
  for (int i = 0; i < frame_count && image_count < MAX_IMAGES; i++) {
    if (find_image(images, image_count, frames[i]) != -1) {
      continue;
    }
    if (image_for_address(frames[i], &images[image_count])) {
      image_count++;
    }
  }

  fputs("\n# mixar symbolication v1\n", fp);
  fprintf(fp, "mixar_version %s\n", MIXAR_APP_VERSION);
  fprintf(fp, "git_sha %s\n", MIXAR_GIT_SHA);
  fprintf(fp, "arch %s\n", arch_name());
  for (int i = 0; i < image_count; i++) {
    write_image(fp, images[i]);
  }
  for (int i = 0; i < frame_count; i++) {
    fprintf(fp, "frame %d 0x%016" PRIx64 "\n", i, frames[i]);
  }
  fputs("\n", fp);
}
