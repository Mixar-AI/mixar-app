/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Host-side dispatch of Blender's BSL kernels. Stub the VBO backend and supply
 * already packed normals and attributes. Exercise the actual extractor branches. */
#include <algorithm>
#include <array>
#include <cassert>
#include <cstdint>
#include <cstring>
#include <memory>
#include <numeric>
#include <vector>

#include "mixar_small_mesh.hh"
using namespace blender::draw;
using uchar = unsigned char;
using uint = unsigned int;
#define BLI_assert assert
#define BLI_assert_unreachable() std::abort()
#define ELEM(a, b, c) ((a) == (b) || (a) == (c))

struct IndexRange : std::vector<int> {
  explicit IndexRange(int n) : vector(n)
  {
    std::iota(begin(), end(), 0);
  }
};
template<class T> struct Array : std::vector<T> {
  using std::vector<T>::vector;
  IndexRange index_range() const
  {
    return IndexRange(this->size());
  }
  auto as_mutable_span();
  const Array &as_span() const
  {
    return *this;
  }
};
template<class T> struct MutableSpan {
  T *p;
  int n;
  T *data() const
  {
    return p;
  }
  T &operator[](int i) const
  {
    assert(i >= 0 && i < n);
    return p[i];
  }
  int size_in_bytes() const
  {
    return n * sizeof(T);
  }
  MutableSpan take_front(int k) const
  {
    return {p, k};
  }
  MutableSpan take_back(int k) const
  {
    return {p + n - k, k};
  }
  void copy_from(const Array<T> &a)
  {
    assert(a.size() == n);
    std::copy(a.begin(), a.end(), p);
  }
};
template<class T> auto Array<T>::as_mutable_span()
{
  return MutableSpan<T>{this->data(), int(this->size())};
}
template<class T> struct Span : Array<T> {
  using Array<T>::Array;
  int size_in_bytes() const
  {
    return this->size() * sizeof(T);
  }
};
struct float3 {
  float x, y, z;
};
struct float4 {
  float3 xyz;
  float w;
  float4(float3 v, float f) : xyz(v), w(f) {}
};
template<> struct Span<float3> {
  const float3 *p;
  int n;
  Span(const float3 *v, int count) : p(v), n(count) {}
  float3 operator[](int i) const
  {
    return p[i];
  }
  int size_in_bytes() const
  {
    return n * sizeof(float3);
  }
};
namespace threading {
template<class F> void memory_bandwidth_bound_task(int64_t, F f)
{
  f();
}
template<class F> void parallel_for(IndexRange r, int, F f)
{
  f(r);
}
}  // namespace threading
namespace bke {
enum class AttrDomain { Point, Edge, Face };
enum class MeshNormalDomain { Point, Face, Corner };
}  // namespace bke
enum class MeshExtractType { Mesh };
struct MeshBufferCache {};
struct Mesh {
  std::vector<float3> vert_data;
};
constexpr int CD_ORCO = 0;
auto CustomData_get_layer(const std::vector<float3> *v, int)
{
  return v->data();
}
struct MeshRenderData {
  MeshExtractType extract_type = MeshExtractType::Mesh;
  Mesh *mesh;
  int corners_num, verts_num = 97, edges_num = 223, faces_num, loose_indices_num = 7;
  Span<int> corner_verts, corner_edges;
  Array<IndexRange> faces;
  std::vector<uint> offsets{0};
  bke::MeshNormalDomain normals_domain;
};
struct GPUVertFormat {
  int stride;
};
namespace gpu {
enum class VertAttrType { SFLOAT_32_32_32_32 };
struct VertBuf {
  GPUVertFormat format;
  std::vector<uchar> bytes;
  template<class T> MutableSpan<T> data()
  {
    return {reinterpret_cast<T *>(bytes.data()), int(bytes.size() / sizeof(T))};
  }
};
using VertBufPtr = std::unique_ptr<VertBuf>;
}  // namespace gpu
GPUVertFormat GPU_vertformat_from_attribute(const char *, gpu::VertAttrType)
{
  return {16};
}
auto GPU_vertbuf_get_format(gpu::VertBuf *b)
{
  return &b->format;
}
auto GPU_vertbuf_create_with_format(GPUVertFormat f)
{
  return new gpu::VertBuf{f};
}
void GPU_vertbuf_data_alloc(gpu::VertBuf &v, int n)
{
  v.bytes.resize(n * v.format.stride, 0xcd);
}
auto vbo_create(GPUVertFormat f, int n)
{
  gpu::VertBufPtr v(GPU_vertbuf_create_with_format(f));
  GPU_vertbuf_data_alloc(*v, n);
  return v;
}
auto GPU_vertbuf_create_on_device(GPUVertFormat f, int n)
{
  return vbo_create(f, n);
}

struct uint3 {
  uint x;
};
template<class T> struct Resources {
  const T *src;
  T *dst;
  const int *indices;
  const uint *face_offsets;
  int start, count;
};
// clang-format off
template<class T> void gather(Resources<T> &srt, uint3 global_id)
// gather_main
template<class T> void scatter(Resources<T> &srt, uint3 global_id)
// scatter_faces_main
// clang-format on

int dispatches = 0;
template<int Words>
void kernel(const MeshRenderData &mr, gpu::VertBuf &src, gpu::VertBuf &dst, const int *indices)
{
  using Packed = std::array<uint32_t, Words>;
  std::vector<Packed> input(src.bytes.size() / sizeof(Packed)), output(mr.corners_num);
  std::memcpy(input.data(), src.bytes.data(), src.bytes.size());
  Resources<Packed> srt{input.data(),
                        output.data(),
                        indices,
                        mr.offsets.data(),
                        0,
                        indices ? mr.corners_num : mr.faces_num};
  for (uint i = 0; i < srt.count + 3; ++i)
    indices ? gather(srt, {i}) : scatter(srt, {i});
  std::memcpy(dst.bytes.data(), output.data(), output.size() * sizeof(Packed));
  ++dispatches;
}
void dispatch(const MeshRenderData &mr, gpu::VertBuf &src, gpu::VertBuf &dst, const int *indices)
{
  switch (src.format.stride) {
    case 4:
      return kernel<1>(mr, src, dst, indices);
    case 8:
      return kernel<2>(mr, src, dst, indices);
    case 12:
      return kernel<3>(mr, src, dst, indices);
    case 16:
      return kernel<4>(mr, src, dst, indices);
    default:
      std::abort();
  }
}
#define COPY(name, indices) \
  void name(const MeshRenderData &mr, MeshBufferCache &, gpu::VertBuf &a, gpu::VertBuf &b) \
  { \
    dispatch(mr, a, b, indices); \
  }
COPY(gather_vert_to_corner_gpu, mr.corner_verts.data())
COPY(gather_edge_to_corner_gpu, mr.corner_edges.data())
COPY(scatter_face_to_corner_gpu, nullptr)

void pattern(uchar *dst, int n, int seed)
{
  for (int i = 0; i < n; ++i)
    dst[i] = uchar((i * 71 ^ (i >> 4)) + seed);
}
#define NORMALS(domain, seed) \
  template<class T> \
  void extract_##domain##_normals_mesh(const MeshRenderData &, MutableSpan<T> a) \
  { \
    pattern(reinterpret_cast<uchar *>(a.data()), a.size_in_bytes(), seed); \
  } \
  template<class T> void extract_##domain##_normals_bm(const MeshRenderData &, MutableSpan<T>) \
  { \
    std::abort(); \
  }
NORMALS(vert, 13)
NORMALS(face, 25)
NORMALS(corner, 47)
template<class T>
void loose_data_upload(const MeshRenderData &mr, const Array<T> &a, gpu::VertBuf &v)
{
  std::memcpy(v.bytes.data() + mr.corners_num * sizeof(T), a.data(), a.size() * sizeof(T));
}

// EXTRACTORS

void check(const gpu::VertBufPtr &expected, const gpu::VertBufPtr &actual, bool uses_gpu)
{
  assert(dispatches == int(uses_gpu));
  assert(expected->format.stride == actual->format.stride);
  assert(expected->bytes == actual->bytes);
}
template<class T> void normals(MeshRenderData &mr, MeshBufferCache &cache, bool gpu)
{
  for (auto domain :
       {bke::MeshNormalDomain::Point, bke::MeshNormalDomain::Face, bke::MeshNormalDomain::Corner})
  {
    mr.normals_domain = domain;
    auto ref = reference_extract_normals<T>(mr, cache, {sizeof(T)});
    dispatches = 0;
    check(ref,
          extract_normals<T>(mr, cache, {sizeof(T)}),
          gpu && domain != bke::MeshNormalDomain::Corner);
  }
}
int main()
{
  for (int n : {3, 1023, 1024, 1025}) {
    Mesh mesh;
    MeshBufferCache cache;
    MeshRenderData mr;
    mr.mesh = &mesh;
    mr.corners_num = n;
    if (n == 3) {
      mr.verts_num = mr.edges_num = 3;
    }
    for (int i = 0; i < mr.verts_num; ++i)
      mesh.vert_data.push_back({i * 1.25f, -0.0f, -float(i)});
    for (int i = 0; i < n; ++i) {
      mr.corner_verts.push_back((i * 7) % mr.verts_num);
      mr.corner_edges.push_back((i * 13) % mr.edges_num);
    }
    while (mr.offsets.back() < n) {
      int left = n - mr.offsets.back();
      int size = left < 10 ? left : 3 + mr.faces.size() % 5;
      auto &face = mr.faces.emplace_back(size);
      for (int &i : face)
        i += mr.offsets.back();
      mr.offsets.push_back(mr.offsets.back() + size);
    }
    mr.faces_num = mr.faces.size();
    bool gpu = n > 1024;
    normals<uint32_t>(mr, cache, gpu);
    normals<std::array<uint16_t, 4>>(mr, cache, gpu);
    auto ref = reference_extract_orco(mr, cache);
    dispatches = 0;
    check(ref, extract_orco(mr, cache), gpu);
    using Domain = bke::AttrDomain;
    for (int stride : {4, 8, 12, 16}) {
      for (auto domain : {Domain::Point, Domain::Edge, Domain::Face}) {
        int count = domain == Domain::Point ? mr.verts_num :
                    domain == Domain::Edge  ? mr.edges_num :
                                              mr.faces_num;
        auto src = vbo_create({stride}, count);
        pattern(src->bytes.data(), src->bytes.size(), count);
        auto expected = reference_copy_to_corners_gpu(mr, cache, domain, *src, {stride});
        dispatches = 0;
        check(expected, copy_to_corners_gpu(mr, cache, domain, *src, {stride}), gpu);
      }
    }
  }
}
