/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <mutex>
#include <unordered_set>

#include "DNA_image_types.h"
#include "DNA_modifier_types.h"
#include "DNA_object_types.h"
#include "DNA_sound_types.h"
#include "DNA_vfont_types.h"
#include "DNA_volume_types.h"
#include "BKE_bake_geometry_nodes_modifier.hh"
#include "BKE_bake_geometry_nodes_modifier_pack.hh"
#include "BKE_image.hh"
#include "BKE_object.hh"
#include "BKE_object_types.hh"
#include "BKE_paint.hh"
#include "BKE_vfont.hh"
#include "BLI_memory_utils.hh"
#include "BLI_implicit_sharing.hh"
#include "IMB_cache.hh"
#include "../../blenkernel/intern/image_intern.hh"
#include "../../modifiers/MOD_nodes.hh"

namespace blender::snapshot {

/* Synchronize the existing edit/sculpt result exactly as base does, without
 * consuming the undo system's pending-flush notification. */
static void flush_edits(Main *main)
{
  const bool pending = main->is_memfile_undo_flush_needed;
  BLI_SCOPED_DEFER([&]() { main->is_memfile_undo_flush_needed |= pending; });
  for (Object &ob : main->objects) {
    if (ob.mode & OB_MODE_SCULPT) {
      const auto &session = ob.runtime->sculpt_session;
      const bool needs_flush = session && session->needs_flush_to_id;
      ED_editors_flush_edits_for_object(main, &ob);
      if (needs_flush && session) {
        session->needs_flush_to_id = true;
      }
    }
    else if (ob.mode & OB_MODE_EDIT) {
      const char *flag = BKE_object_data_editmode_flush_ptr_get(ob.data);
      const char saved = flag ? *flag : 0;
      ED_editors_flush_edits_for_object(main, &ob);
      /* editmode_load may replace the edit structure. Reacquire its flag. */
      if (char *current = BKE_object_data_editmode_flush_ptr_get(ob.data)) {
        *current |= saved;
      }
    }
  }
}

/* Packing an external file clears automatic paint even though it only reads
 * the older disk pixels. Preserve the recovery list through project autopack. */
static void pack_project(Main &main, ReportList *reports)
{
  std::vector<std::pair<Image *, ListBaseT<ImagePackedFile>>> paint;
  BLI_SCOPED_DEFER([&]() {
    for (auto &[image, files] : paint) {
      image->autosave_packedfiles = files;
      image->flag |= IMA_AUTOSAVE_TEMPPACK;
    }
  });
  for (Image &image : main.images) {
    if (!image.autosave_packedfiles.is_empty() && image.packedfiles.is_empty() &&
        ELEM(image.source, IMA_SRC_FILE, IMA_SRC_TILED))
    {
      paint.emplace_back(&image, image.autosave_packedfiles);
      image.autosave_packedfiles.clear_no_delete();
    }
  }
  BKE_packedfile_pack_all(&main, reports, false);
}

/* Main-thread scope around the writer only. Keep every temporary address alive
 * until the last ID has been serialized. No handler runs inside this scope. */
class Payload {
  struct ImageState {
    Image *image;
    ListBaseT<ImagePackedFile> autosave;
    ListBaseT<ImageView> views;
    eImageFormat_ViewsFormat format;
    eImage_Flag flag;
    bool autopack;
  };
  struct Bake {
    NodesModifierBake *bake;
    NodesModifierBakeTarget target;
  };
  std::vector<ImageState> images;
  std::vector<PackedFile **> packed;
  std::vector<Bake> bakes;

  void detach(Image &image, const bool autopack)
  {
    images.push_back({&image, image.autosave_packedfiles, image.views,
                      image.views_format, image.flag, autopack});
    image.autosave_packedfiles.clear_no_delete();
    image.views.clear_no_delete();
    BLI_duplicatelist(&image.views, &images.back().views);
  }

  /* Same cache keys and view order as BKE_image_autosave_memorypack at
   * the 5.3 pin. Only the private ImBuf sees a format change. */
  static bool encode(Image &image)
  {
    const bool tiled = image.source == IMA_SRC_TILED;
    const bool multi = BKE_image_is_multiview(&image);
    const bool stereo = image.views_format == R_IMF_VIEWS_STEREO_3D;
    const int views = multi && !stereo ? image.views.count() : 1;
    for (int view = 0; view < views; ++view) {
      for (ImageTile &tile : image.tiles) {
        const int entry = tiled ? tile.tile_number : 0;
        ImageCacheKey key{multi || tiled ? IMA_MAKE_INDEX(entry, view) : IMA_NO_INDEX};
        ImBuf *source = nullptr;
        {
          std::scoped_lock lock(image.runtime->cache_mutex);
          if (image.runtime->cache) {
            source = IMB_cache_get(image.runtime->cache, &key, nullptr);
          }
        }
        if (!source) {
          /* An uncached tile cannot contain unsaved pixels. */
          continue;
        }
        using Buffer = std::unique_ptr<ImBuf, decltype(&IMB_freeImBuf)>;
        Buffer input(source, IMB_freeImBuf);
        Buffer copy(IMB_dupImBuf(source), IMB_freeImBuf);
        if (!copy) {
          return false;
        }
        copy->ftype = copy->float_data() ? IMB_FTYPE_OPENEXR : IMB_FTYPE_PNG;
        Vector<uint8_t> bytes = IMB_save_image_to_buffer(copy.get(), ImBufFlags::ByteData);
        if (bytes.is_empty() || bytes.size() > INT_MAX) {
          return false; /* PackedFile.size is signed 32-bit DNA. */
        }
        ImagePackedFile *file = MEM_new<ImagePackedFile>(__func__);
        BLI_addtail(&image.autosave_packedfiles, file);
        auto *owner = new ImplicitSharedValue<Vector<uint8_t>>(std::move(bytes));
        file->packedfile = BKE_packedfile_new_from_memory(
            owner->data.data(), int(owner->data.size()), owner);
        file->view = view;
        file->tile_number = tile.tile_number;
        if (tiled) {
          ImageUser user{};
          BKE_imageuser_default(&user);
          user.tile = tile.tile_number;
          BKE_image_user_file_path(&user, &image, file->filepath);
        }
        else if (multi) {
          auto *iv = static_cast<ImageView *>(BLI_findlink(&image.views, view));
          if (!iv) {
            return false;
          }
          if (stereo) {
            BLI_path_suffix(iv->filepath, FILE_MAX, STEREO_LEFT_SUFFIX, "");
          }
          STRNCPY(file->filepath, iv->filepath);
        }
        else {
          STRNCPY(file->filepath, source->filepath.c_str());
        }
      }
    }
    if (multi) {
      image.views_format = R_IMF_VIEWS_INDIVIDUAL;
    }
    image.flag |= IMA_AUTOSAVE_TEMPPACK;
    return !image.autosave_packedfiles.is_empty();
  }

  /* A complete encode replaces the last recovery image. Failed encodes
   * and automatic packing from disk must keep the previous bytes. */
  static void finish_image(ImageState &old, const bool encoded)
  {
    Image &image = *old.image;
    if (encoded) {
      std::swap(image.autosave_packedfiles, old.autosave);
      old.flag |= IMA_AUTOSAVE_TEMPPACK;
    }
    BKE_image_clear_autosave(&image);
    image.autosave_packedfiles = old.autosave;
    image.flag = old.flag;
  }

  static void restore_views(ImageState &old)
  {
    Image &image = *old.image;
    BKE_image_free_views(&image);
    image.views = old.views;
    image.views_format = old.format;
  }

 public:
  ~Payload()
  {
    for (ImageState &old : images) {
      if (old.autopack) {
        BKE_image_free_packedfiles(old.image);
      }
      restore_views(old);
    }
    for (PackedFile **slot : packed) {
      if (*slot) {
        BKE_packedfile_free(*slot);
        *slot = nullptr;
      }
    }
    for (const Bake &entry : bakes) {
      if (entry.bake->packed) {
        nodes_modifier_packed_bake_free(entry.bake->packed);
        entry.bake->packed = nullptr;
        entry.bake->bake_target = entry.target;
      }
    }
  }

  void recovery(Main &main, ReportList *reports)
  {
    /* Only consecutive failures are suppressed. Never retain an Image pointer. */
    static std::unordered_set<uint32_t> previous;
    std::unordered_set<uint32_t> failed;
    /* Mirror ED_image_internal_autosave_flush eligibility, including
     * pathless generated images and dirty packed/tiled images. */
    for (Image &image : main.images) {
      bool writable = false;
      if (!ELEM(image.source, IMA_SRC_FILE, IMA_SRC_GENERATED, IMA_SRC_TILED) ||
          ELEM(image.type, IMA_TYPE_R_RESULT, IMA_TYPE_COMPOSITE) ||
          !BKE_image_is_dirty_writable(&image, &writable))
      {
        continue;
      }
      if (BKE_image_has_packedfile(&image) || image.source == IMA_SRC_GENERATED ||
          (image.source == IMA_SRC_TILED && !BKE_image_has_filepath(&image)) ||
          (writable && (strchr(image.filepath, '/') || strchr(image.filepath, '\\'))))
      {
        detach(image, false);
        bool encoded = false;
        try {
          encoded = encode(image);
        }
        catch (const std::exception &) {
          /* Discard partial tiles and keep processing independent images. */
        }
        finish_image(images.back(), encoded);
        if (!encoded) {
          restore_views(images.back());
          images.pop_back();
          failed.insert(image.id.session_uid);
          if (!previous.contains(image.id.session_uid)) {
            BKE_reportf(reports,
                        RPT_WARNING,
                        "Could not save new paint for image '%s'",
                        image.id.name + 2);
          }
        }
      }
    }
    previous.swap(failed);
  }

  void autopack(Main &main, ReportList *reports)
  {
    for (Image &image : main.images) {
      if (image.packedfiles.is_empty() && ID_IS_EDITABLE(&image) &&
          ELEM(image.source, IMA_SRC_FILE, IMA_SRC_TILED))
      {
        detach(image, true);
        BLI_SCOPED_DEFER([&]() { finish_image(images.back(), false); });
        BKE_image_packfiles(reports, &image, ID_BLEND_PATH(&main, &image.id));
      }
    }
    auto pack = [&](auto &id) {
      if (!id.packedfile && ID_IS_EDITABLE(&id)) {
        packed.push_back(&id.packedfile);
        id.packedfile = BKE_packedfile_new(reports, id.filepath, BKE_main_blendfile_path(&main));
      }
    };
    for (VFont &font : main.fonts) {
      if (!BKE_vfont_is_builtin(&font)) {
        pack(font);
      }
    }
    for (bSound &sound : main.sounds) {
      pack(sound);
    }
    for (Volume &volume : main.volumes) {
      pack(volume);
    }
    /* Avoid pack_geometry_nodes_bake's live cache reset and DEG tag. */
    for (Object &object : main.objects) {
      if (ID_IS_LINKED(&object)) {
        continue;
      }
      for (ModifierData &md : object.modifiers) {
        if (md.type != eModifierType_Nodes) {
          continue;
        }
        auto &nodes = reinterpret_cast<NodesModifierData &>(md);
        for (NodesModifierBake &bake : MutableSpan{nodes.bakes, nodes.bakes_num}) {
          if (bake.packed) {
            continue;
          }
          if (auto path = bke::bake::get_node_bake_path(main, object, nodes, bake.id)) {
            bakes.push_back({&bake, bake.bake_target});
            bake.packed = bke::bake::pack_bake_from_disk(*path, reports);
            if (bake.packed) {
              bake.bake_target = NODES_MODIFIER_BAKE_TARGET_PACKED;
            }
          }
        }
      }
    }
  }
};

}  // namespace blender::snapshot
