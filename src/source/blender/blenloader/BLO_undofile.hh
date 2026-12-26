/* SPDX-FileCopyrightText: 2004 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup blenloader
 * External write-file function prototypes.
 */

#include "BLI_filereader.hh"
#include "BLI_function_ref.hh"
#include "BLI_implicit_sharing.hh"
#include "BLI_map.hh"
#include "BLI_span.hh"
#include "BLI_vector.hh"

#include "DNA_listBase.h"

namespace blender {

struct Main;
struct Scene;
struct WriteData;
struct WriteDataStableAddressIDs;

struct ID;
struct IDProperty;
/** Read a private SDNA_CMP_EQUAL block. Free with MEM_delete_void.
 * Pointers are serialized keys and must never be followed. */
void *BLO_undo_read_value(int sdna, const void *data, size_t size);

struct UndoPropertyBlock {
  const void *address;
  void *data;
  int64_t size;
  int group_count = 0;
};

/** Takes the private block allocations. Inputs are trusted in-process memfile
 * DATA only. Returns directly linked trees, with ID links still unresolved. */
bool BLO_undo_read_properties(Span<UndoPropertyBlock> blocks,
                              IDProperty **properties,
                              IDProperty **system_properties);

struct Object;
struct ModifierData;
/* Only prevalidated local Bevel/Solidify stacks, no ID links. Consumes blocks. */
bool BLO_undo_read_modifiers(Object &owner, ListBaseT<ModifierData> &list,
                             Span<UndoPropertyBlock> blocks);

/* Pin keys are aligned allocations, often with an identical page offset.
 * Mix high address bits into the hash, leaving the actual file keys intact. */
struct UndoPinHash {
  uint64_t operator()(uint64_t key) const
  {
    const uint64_t value = key * UINT64_C(0x9e3779b97f4a7c15);
    return value ^ (value >> 32);
  }
};
template<typename Value>
using UndoPinMap = Map<uint64_t, Value, 0, DefaultProbingStrategy, UndoPinHash>;

struct UndoPin {
  uint64_t address;
  const void *data;
  const ImplicitSharingInfo *owner;
  size_t bytes;
  bool operator==(const UndoPin &) const = default;
};

struct MemFileSharedStorage {
  /* One strong user per entry per immutable table. Files referencing it
   * share those users. The initial charge remains a conservative estimate. */
  size_t charge = 0;
  bool pooled = false;
  Vector<UndoPin> order;
  int files = 1;
  /**
   * Maps the address id to the shared data and corresponding sharing info..
   */
  UndoPinMap<ImplicitSharingInfoAndData> sharing_info_by_address_id;
  /**
   * Mixar per-tab undo: the byte size of each shared array (what its writer said),
   * so a change check can compare two arrays' contents: an unchanged array is
   * often a fresh copy at a new address (copy-on-write on a mutable access).
   */
  UndoPinMap<size_t> size_by_address_id;

  ~MemFileSharedStorage();
};

struct MemFileChunk {
  void *next, *prev;
  const char *buf;
  /** Size in bytes. */
  size_t size;
  /** When true, this chunk doesn't own the memory, it's shared with a previous #MemFileChunk */
  bool is_identical;
  /**
   * When true, this chunk is also identical to the one in the next step (used by undo code to
   * detect unchanged IDs).
   * Defined when writing the next step (i.e. last undo step has those always false).
   */
  bool is_identical_future;
  /**
   * Session UID of the ID being currently written (MAIN_ID_SESSION_UID_UNSET when not writing
   * ID-related data). Used to find matching chunks in previous memundo step.
   */
  uint id_session_uid;
};

struct MemFile {
  ListBaseT<MemFileChunk> chunks;
  size_t size;
  /**
   * Some data is not serialized into a new buffer because the undo-step can take ownership of it
   * without making a copy. This is faster and requires less memory.
   */
  MemFileSharedStorage *shared_storage;
  /* Private to a synchronous live comparison. Never shared with a step. */
  struct MemArena *probe_arena;
  /* An ordinary first chunk stands for each repeated single-ID page until
   * a reader or an ownership transfer needs the intrusive list. */
  struct UndoHeaderPages *pages;
};

/** Resolve the requested first chunks without expanding identical header pages. */
void BLO_memfile_find_runs(const MemFile &file, Map<uint, const MemFileChunk *> &runs);
void BLO_memfile_expand(MemFile *file);
void BLO_memfile_begin_probe(MemFile *file);
void BLO_memfile_profile_step(const MemFile &file);

struct MemFileWriteData {
  MemFile *written_memfile;
  MemFile *reference_memfile;

  uint current_id_session_uid;
  MemFileChunk *reference_current_chunk;

  /** Maps an ID session uid to its first reference MemFileChunk, if existing. */
  Map<uint, MemFileChunk *> id_session_uid_mapping;
};

struct MemFileUndoData {
  char filepath[/*FILE_MAX*/ 1024];
  MemFile memfile;
  size_t undo_size;
};

/* FileReader-compatible wrapper for reading MemFiles */
struct UndoReader {
  FileReader reader;

  MemFile *memfile;
  int undo_direction;

  bool memchunk_identical;
  /* The stock reader cursor belongs to this file, like UndoRunReader's. */
  size_t seek, chunk_start;
  MemFileChunk *chunk;
};

/* Actually only used `writefile.cc`. */

void BLO_memfile_write_init(WriteData *wd,
                            MemFileWriteData *mem_data,
                            MemFile *written_memfile,
                            MemFile *reference_memfile);
void BLO_memfile_write_finalize(WriteData *wd, MemFileWriteData *mem_data);

void BLO_memfile_chunk_add(MemFileWriteData *mem_data, const char *buf, size_t size);

/* exports */

/**
 * Not memfile itself.
 */
/* **************** support for memory-write, for undo buffers *************** */

void BLO_memfile_free(MemFile *memfile);

/** Check the native prefix before un-applying a preceding mode delta. */
bool BLO_undo_can_open(const MemFile *file);

/** Defer destructive editor teardown until the actual reader opened its input. */
bool BLO_undo_decode_with_setup(MemFile *file, FunctionRef<void()> setup, FunctionRef<bool()> decode);

/** A false result leaves Main and editor state untouched. */
bool BLO_undo_read_batch(Main &main, MemFile &file, int direction, FunctionRef<void()> setup);

/** Synchronous proof only. Release with BLO_undo_release_live before the source step. */
bool BLO_undo_capture_live(Main *main, const MemFile *source, MemFile *out,
                           Vector<MemFileChunk> &headers,
                           const Vector<ID *> &ids,
                           const Vector<ID *> &linked_ids);
/** Independent, bounded post-read runs. Caller owns out even on failure. */
bool BLO_undo_capture_restored(const Vector<ID *> &ids, MemFile *out);
void BLO_undo_release_live(MemFile *file, Vector<MemFileChunk> &headers);
/**
 * Result is that 'first' is being freed.
 * Transfer shared buffers and their byte charges to the immediate successor.
 * A caller removing a middle step also repairs the previous file's future bits.
 */
void BLO_memfile_merge(MemFile *first, MemFile *second);
/**
 * Clear is_identical_future before adding next memfile.
 */
void BLO_memfile_clear_future(MemFile *memfile);

/* Utilities. */

Main *BLO_memfile_main_get(MemFile *memfile, Main *bmain, Scene **r_scene);

FileReader *BLO_memfile_new_filereader(MemFile *memfile, int undo_direction);

}  // namespace blender
