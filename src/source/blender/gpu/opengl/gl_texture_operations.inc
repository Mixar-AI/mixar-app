/* SPDX-FileCopyrightText: 2020 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* -------------------------------------------------------------------- */
/** \name Operations
 * \{ */

void GLTexture::update_sub_direct_state_access(
    int mip, int offset[3], int extent[3], GLenum format, GLenum type, const void *data)
{
  if (format_flag_ & GPU_FORMAT_COMPRESSED) {
    size_t size = ((extent[0] + 3) / 4) * ((extent[1] + 3) / 4) * to_block_size(format_);
    switch (this->dimensions_count()) {
      default:
      case 1:
        glCompressedTextureSubImage1D(tex_id_, mip, offset[0], extent[0], format, size, data);
        break;
      case 2:
        glCompressedTextureSubImage2D(
            tex_id_, mip, UNPACK2(offset), UNPACK2(extent), format, size, data);
        break;
      case 3:
        glCompressedTextureSubImage3D(
            tex_id_, mip, UNPACK3(offset), UNPACK3(extent), format, size, data);
        break;
    }
  }
  else {
    switch (this->dimensions_count()) {
      default:
      case 1:
        glTextureSubImage1D(tex_id_, mip, offset[0], extent[0], format, type, data);
        break;
      case 2:
        glTextureSubImage2D(tex_id_, mip, UNPACK2(offset), UNPACK2(extent), format, type, data);
        break;
      case 3:
        glTextureSubImage3D(tex_id_, mip, UNPACK3(offset), UNPACK3(extent), format, type, data);
        break;
    }
  }

  has_pixels_ = true;
}

void GLTexture::update_sub(int mip,
                           int offset[3],
                           int extent[3],
                           eGPUDataFormat type,
                           const void *data,
                           const uint unpack_row_length)
{
  BLI_assert(validate_data_format(format_, type));
  BLI_assert(data != nullptr);

  if (mip >= mipmaps_) {
    debug::raise_gl_error("Updating a miplvl on a texture too small to have this many levels.");
    return;
  }

  /* If `unpack_row_length` is 0, rows are sequentially stored. Otherwise we unpack data
   * into a staging block, so the half conversion below doesn't happen on the full input. */
  const bool do_texture_unpack = !ELEM(unpack_row_length, 0, extent[0]);

  /* Unpack `data` if `unpack_row_length` is set. */
  std::unique_ptr<uint8_t, MEM_smart_ptr_deleter<uint8_t>> unpack_buffer = nullptr;
  if (do_texture_unpack) {
    BLI_assert_msg(!(format_flag_ & GPU_FORMAT_COMPRESSED),
                   "Compressed data with unpack_row_length != 0 is not supported.");
    BLI_assert_msg(extent[2] <= 1,
                   "3D texture data with unpack_row_length != 0 is not supported.");

    size_t src_row_stride = unpack_row_length * to_bytesize(format_, type);
    size_t dst_row_stride = max_ii(extent[0], 1) * to_bytesize(format_, type);
    size_t dst_total_count = dst_row_stride * max_ii(extent[1], 1) * max_ii(extent[2], 1);

    /* Allocate buffer to size necessary for gather */
    unpack_buffer.reset(
        static_cast<uint8_t *>(MEM_new_uninitialized_aligned(dst_total_count, 128, __func__)));

    /* Strided loop; we advance source and destination pointers separately during a gather. */
    const uint8_t *src_ptr = static_cast<const uint8_t *>(data);
    uint8_t *dst_ptr = unpack_buffer.get();
    for (int y = 0; y < max_ii(extent[1], 1); ++y) {
      std::memcpy(dst_ptr, src_ptr, dst_row_stride);
      src_ptr += src_row_stride;
      dst_ptr += dst_row_stride;
    }

    /* Replace the 'data' ptr with `unpack_buffer`,
     * which has lifetime in the function scope. */
    data = unpack_buffer.get();
  }

  GLenum gl_type = to_gl(type);

  /* If `data` is float and target storage is half, convert to half */
  std::unique_ptr<uint16_t, MEM_smart_ptr_deleter<uint16_t>> clamped_half_buffer = nullptr;
  if (type == GPU_DATA_FLOAT && is_half_float(format_)) {
    size_t dst_pixel_count = max_ii(extent[0], 1) * max_ii(extent[1], 1) * max_ii(extent[2], 1);
    size_t dst_total_count = to_component_len(format_) * dst_pixel_count;

    /* Allocate buffer to size necessary for conversion.. */
    clamped_half_buffer.reset(static_cast<uint16_t *>(
        MEM_new_uninitialized_aligned(sizeof(uint16_t) * dst_total_count, 128, __func__)));

    Span<float> src(static_cast<const float *>(data), dst_total_count);
    MutableSpan<uint16_t> dst(static_cast<uint16_t *>(clamped_half_buffer.get()), dst_total_count);

    constexpr int64_t chunk_size = 4 * 1024 * 1024;
    threading::parallel_for(IndexRange(dst_total_count), chunk_size, [&](const IndexRange range) {
      /* Doing float to half conversion manually to avoid implementation specific behavior
       * regarding Inf and NaNs. Use make finite version to avoid unexpected black pixels on
       * certain implementation. For platform parity we clamp these infinite values to finite
       * values. */
      math::float_to_half_make_finite_array(
          src.slice(range).data(), dst.slice(range).data(), range.size());
    });

    /* Replace the 'data' ptr with `clamped_half_buffer`,
     * which has lifetime in the function scope. */
    data = clamped_half_buffer.get();
    gl_type = to_gl(GPU_DATA_HALF_FLOAT);

    /* If the `data` ptr was previously replaced by `unpack_buffer`,
     * clear `unpack_buffer` as it is no longer necessary. */
    if (do_texture_unpack) {
      unpack_buffer.reset(nullptr);
    }
  }

  /* 16-bit integer formats with integer data does not seem to work correctly in all GPU drivers,
   * so convert to short and use GL_SHORT. */
  std::unique_ptr<int16_t, MEM_smart_ptr_deleter<int16_t>> short_buffer = nullptr;
  if (type == GPU_DATA_INT && is_half_integer(format_)) {
    size_t dst_pixel_count = max_ii(extent[0], 1) * max_ii(extent[1], 1) * max_ii(extent[2], 1);
    size_t dst_total_count = to_component_len(format_) * dst_pixel_count;

    short_buffer.reset(static_cast<int16_t *>(
        MEM_new_uninitialized_aligned(sizeof(int16_t) * dst_total_count, 128, __func__)));

    Span<int32_t> src(static_cast<const int32_t *>(data), dst_total_count);
    MutableSpan<int16_t> dst(static_cast<int16_t *>(short_buffer.get()), dst_total_count);

    constexpr int64_t chunk_size = 4 * 1024 * 1024;
    threading::parallel_for(IndexRange(dst_total_count), chunk_size, [&](const IndexRange range) {
      for (const int64_t i : range) {
        dst[i] = int16_t(src[i]);
      }
    });

    /* Replace the 'data' ptr with `short_buffer`, which has lifetime in the function scope. */
    data = short_buffer.get();
    gl_type = GL_SHORT;

    /* If the `data` ptr was previously replaced by `unpack_buffer`,
     * clear `unpack_buffer` as it is no longer necessary. */
    if (do_texture_unpack) {
      unpack_buffer.reset(nullptr);
    }
  }

  const int dimensions = this->dimensions_count();
  GLenum gl_format = to_gl_data_format(format_);

  /* Some drivers have issues with cubemap & glTextureSubImage3D even if it is correct. */
  if (GLContext::direct_state_access_support && (type_ != GPU_TEXTURE_CUBE)) {
    this->update_sub_direct_state_access(mip, offset, extent, gl_format, gl_type, data);
    return;
  }

  GLContext::state_manager_active_get()->texture_bind_temp(this);
  if (type_ == GPU_TEXTURE_CUBE) {
    for (int i = 0; i < extent[2]; i++) {
      GLenum target = GL_TEXTURE_CUBE_MAP_POSITIVE_X + offset[2] + i;
      glTexSubImage2D(target, mip, UNPACK2(offset), UNPACK2(extent), gl_format, gl_type, data);
    }
  }
  else if (format_flag_ & GPU_FORMAT_COMPRESSED) {
    size_t size = ((extent[0] + 3) / 4) * ((extent[1] + 3) / 4) * to_block_size(format_);
    switch (dimensions) {
      default:
      case 1:
        glCompressedTexSubImage1D(target_, mip, offset[0], extent[0], gl_format, size, data);
        break;
      case 2:
        glCompressedTexSubImage2D(
            target_, mip, UNPACK2(offset), UNPACK2(extent), gl_format, size, data);
        break;
      case 3:
        glCompressedTexSubImage3D(
            target_, mip, UNPACK3(offset), UNPACK3(extent), gl_format, size, data);
        break;
    }
  }
  else {
    switch (dimensions) {
      default:
      case 1:
        glTexSubImage1D(target_, mip, offset[0], extent[0], gl_format, gl_type, data);
        break;
      case 2:
        glTexSubImage2D(target_, mip, UNPACK2(offset), UNPACK2(extent), gl_format, gl_type, data);
        break;
      case 3:
        glTexSubImage3D(target_, mip, UNPACK3(offset), UNPACK3(extent), gl_format, gl_type, data);
        break;
    }
  }

  has_pixels_ = true;
}

void GLTexture::update_sub(int offset[3],
                           int extent[3],
                           eGPUDataFormat format,
                           GPUPixelBuffer *pixbuf)
{
  /* Update texture from pixel buffer. */
  BLI_assert(validate_data_format(format_, format));
  BLI_assert(pixbuf != nullptr);

  const int dimensions = this->dimensions_count();
  GLenum gl_format = to_gl_data_format(format_);
  GLenum gl_type = to_gl(format);

  /* Temporarily Bind texture. */
  GLContext::state_manager_active_get()->texture_bind_temp(this);

  /* Bind pixel buffer for source data. */
  GLint pix_buf_handle = GLint(GPU_pixel_buffer_get_native_handle(pixbuf).handle);
  glBindBuffer(GL_PIXEL_UNPACK_BUFFER, pix_buf_handle);

  switch (dimensions) {
    default:
    case 1:
      glTexSubImage1D(target_, 0, offset[0], extent[0], gl_format, gl_type, nullptr);
      break;
    case 2:
      glTexSubImage2D(target_, 0, UNPACK2(offset), UNPACK2(extent), gl_format, gl_type, nullptr);
      break;
    case 3:
      glTexSubImage3D(target_, 0, UNPACK3(offset), UNPACK3(extent), gl_format, gl_type, nullptr);
      break;
  }

  glBindBuffer(GL_PIXEL_UNPACK_BUFFER, 0);
}

void GLTexture::generate_mipmap()
{
  /* Allow users to provide mipmaps stored in compressed textures.
   * Skip generating mipmaps to avoid overriding the existing ones. */
  if (format_flag_ & GPU_FORMAT_COMPRESSED) {
    return;
  }

  /* Some drivers have bugs when using #glGenerateMipmap with depth textures (see #56789).
   * In this case we just create a complete texture with mipmaps manually without
   * down-sampling. You must initialize the texture levels using other methods. */
  if (format_flag_ & GPU_FORMAT_DEPTH) {
    return;
  }

  /* Down-sample from mip 0 using implementation. */
  if (GLContext::direct_state_access_support) {
    glGenerateTextureMipmap(tex_id_);
  }
  else {
    GLContext::state_manager_active_get()->texture_bind_temp(this);
    glGenerateMipmap(target_);
  }
}

void GLTexture::clear(const double4 data)
{
  /* Note: do not use glClearTexImage, even if it is available (via
   * extension or GL 4.4). It causes GL framebuffer binding to be
   * way slower at least on some drivers (e.g. Win10 / NV RTX 3080,
   * but also reportedly others), as if glClearTexImage causes
   * "pixel data" to exist which is then uploaded CPU -> GPU at bind
   * time. */

  gpu::FrameBuffer *prev_fb = GPU_framebuffer_active_get();

  /* fb->clear_attachment only affects one mip level. Iterate in reverse order so at the end, mip
   * level 0 is bound to the framebuffer. */
  for (int mip = mipmaps_ - 1; mip >= 0; mip--) {
    FrameBuffer *fb = this->framebuffer_get(mip);
    fb->bind(true);
    fb->clear_attachment(this->attachment_type(0), data);
  }

  GPU_framebuffer_bind(prev_fb);
}

void GLTexture::copy_to(Texture *dst_, IndexRange mip_levels)
{
  GLTexture *dst = static_cast<GLTexture *>(dst_);
  GLTexture *src = this;

  BLI_assert(src->w_ == dst->w_ && std::max(src->h_, 1) == std::max(dst->h_, 1) &&
             std::max(src->d_, 1) == std::max(dst->d_, 1));
  BLI_assert((src->format_ == dst->format_) ||
             (src->format_ == TextureFormat::SRGBA_8_8_8_8 &&
              dst->format_ == TextureFormat::UNORM_8_8_8_8) ||
             (src->format_ == TextureFormat::UNORM_8_8_8_8 &&
              dst->format_ == TextureFormat::SRGBA_8_8_8_8));
  BLI_assert((dst->type_ & ~GPU_TEXTURE_ARRAY) & (src->type_ & ~GPU_TEXTURE_ARRAY));

  /* Some drivers have issues with texture views, always make the copy using parent textures. */
  GLTexture *dst_parent = dst->source_texture_ ? static_cast<GLTexture *>(dst->source_texture_) :
                                                 dst;
  GLTexture *src_parent = src->source_texture_ ? static_cast<GLTexture *>(src->source_texture_) :
                                                 src;

  for (int mip : mip_levels) {
    /* NOTE: mip_size_get() won't override any dimension that is equal to 0. */
    int extent[3] = {1, 1, 1};
    this->mip_size_get(mip, extent);
    glCopyImageSubData(src_parent->tex_id_,
                       src_parent->target_,
                       mip + src->mip_min_,
                       0,
                       (src->type_ & GPU_TEXTURE_1D) ? src->view_layer_start_ : 0,
                       (src->type_ & GPU_TEXTURE_1D) ? 0 : src->view_layer_start_,
                       dst_parent->tex_id_,
                       dst_parent->target_,
                       mip + dst->mip_min_,
                       0,
                       (dst->type_ & GPU_TEXTURE_1D) ? dst->view_layer_start_ : 0,
                       (dst->type_ & GPU_TEXTURE_1D) ? 0 : dst->view_layer_start_,
                       UNPACK3(extent));
  }

  has_pixels_ = true;
}

void GLTexture::read(int mip, eGPUDataFormat type, void *data)
{
  BLI_assert(!(format_flag_ & GPU_FORMAT_COMPRESSED));
  BLI_assert(mip <= mipmaps_ || mip == 0);
  BLI_assert(validate_data_format(format_, type));

  size_t texture_size = read_size_get(mip, type);
  GLenum gl_format = to_gl_data_format(
      format_ == TextureFormat::SFLOAT_32_DEPTH_UINT_8 ? TextureFormat::SFLOAT_32_DEPTH : format_);
  GLenum gl_type = to_gl(type);

  const int3 extent = mip_size_get(mip);

  if (is_texture_view() && format_get() == source_texture_->format_get()) {
    /* Read from the source texture, since OpenGL drivers don't seem to handle dimensions well,
     * but this only works if the view and the texture formats match. */
    glGetTextureSubImage(static_cast<GLTexture *>(source_texture_)->tex_id_,
                         mip + mip_min_,
                         0,
                         (type_ & GPU_TEXTURE_1D) ? view_layer_start_ : 0,
                         (type_ & GPU_TEXTURE_1D) ? 0 : view_layer_start_,
                         extent.x,
                         extent.y,
                         extent.z,
                         gl_format,
                         gl_type,
                         texture_size,
                         data);
  }
  else {
    glGetTextureSubImage(tex_id_,
                         mip,
                         0,
                         0,
                         0,
                         extent.x,
                         extent.y,
                         extent.z,
                         gl_format,
                         gl_type,
                         texture_size,
                         data);
  }
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Getters & setters
 * \{ */

void GLTexture::swizzle_set(const char swizzle[4])
{
  GLint gl_swizzle[4] = {GLint(swizzle_to_gl(swizzle[0])),
                         GLint(swizzle_to_gl(swizzle[1])),
                         GLint(swizzle_to_gl(swizzle[2])),
                         GLint(swizzle_to_gl(swizzle[3]))};
  if (GLContext::direct_state_access_support) {
    glTextureParameteriv(tex_id_, GL_TEXTURE_SWIZZLE_RGBA, gl_swizzle);
  }
  else {
    GLContext::state_manager_active_get()->texture_bind_temp(this);
    glTexParameteriv(target_, GL_TEXTURE_SWIZZLE_RGBA, gl_swizzle);
  }
}

void GLTexture::stencil_texture_mode_set(bool use_stencil)
{
  BLI_assert(GLContext::stencil_texturing_support);
  GLint value = use_stencil ? GL_STENCIL_INDEX : GL_DEPTH_COMPONENT;
  if (GLContext::direct_state_access_support) {
    glTextureParameteri(tex_id_, GL_DEPTH_STENCIL_TEXTURE_MODE, value);
  }
  else {
    GLContext::state_manager_active_get()->texture_bind_temp(this);
    glTexParameteri(target_, GL_DEPTH_STENCIL_TEXTURE_MODE, value);
  }
}

void GLTexture::mip_range_set(int min, int max)
{
  BLI_assert(min <= max && min >= 0 && max <= mipmaps_);
  mip_min_ = min;
  mip_max_ = max;
  if (GLContext::direct_state_access_support) {
    glTextureParameteri(tex_id_, GL_TEXTURE_BASE_LEVEL, min);
    glTextureParameteri(tex_id_, GL_TEXTURE_MAX_LEVEL, max);
  }
  else {
    GLContext::state_manager_active_get()->texture_bind_temp(this);
    glTexParameteri(target_, GL_TEXTURE_BASE_LEVEL, min);
    glTexParameteri(target_, GL_TEXTURE_MAX_LEVEL, max);
  }
}

FrameBuffer *GLTexture::framebuffer_get(int mip)
{
  if (framebuffer_) {
    GLFrameBuffer *gl_framebuffer = static_cast<GLFrameBuffer *>(framebuffer_);
    if (gl_framebuffer->context_get() == GLContext::get()) {
      if (framebuffer_mip_ != mip) {
        framebuffer_->attachment_set(this->attachment_type(0),
                                     GPU_ATTACHMENT_TEXTURE_MIP(this, mip));
        framebuffer_mip_ = mip;
      }
      return framebuffer_;
    }

    /* Textures can be shared between contexts but this helper framebuffer cannot. */
    GPU_framebuffer_free(framebuffer_);
    framebuffer_ = nullptr;
  }
  BLI_assert(!(type_ & GPU_TEXTURE_1D));
  framebuffer_ = GPU_framebuffer_create(name_.c_str());
  framebuffer_->attachment_set(this->attachment_type(0), GPU_ATTACHMENT_TEXTURE_MIP(this, mip));
  framebuffer_mip_ = mip;
  has_pixels_ = true;
  return framebuffer_;
}

/** \} */
