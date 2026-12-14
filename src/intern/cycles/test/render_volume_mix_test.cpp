/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include <gtest/gtest.h>

#include "device/device.h"
#include "scene/scene.h"
#include "scene/shader.h"
#include "scene/shader_graph.h"
#include "scene/shader_nodes.h"
#include "scene/svm.h"
#include "util/progress.h"
#include "util/stats.h"

CCL_NAMESPACE_BEGIN

TEST(RenderVolume, legacy_mix_rgb)
{
  ColorSpaceManager::init_fallback_config();
  Stats stats;
  Profiler profiler;
  DeviceInfo info;
  auto device = Device::create(info, stats, profiler, true);
  Scene scene(SceneParams(), device.get());

  for (const bool linked_factor : {false, true}) {
    auto graph = make_unique<ShaderGraph>();
    auto *noise = graph->create_node<NoiseTextureNode>();
    auto *mix = graph->create_node<MixNode>();
    auto *absorption = graph->create_node<AbsorptionVolumeNode>();

    /* Keep the legacy Mix alive through constant folding, even with a fixed factor. */
    graph->connect(noise->output("Color"), mix->input("Color1"));
    mix->set_color2(make_float3(1.0f, 0.0f, 0.0f));
    if (linked_factor) {
      graph->connect(noise->output("Fac"), mix->input("Fac"));
    }
    graph->connect(mix->output("Color"), absorption->input("Color"));
    graph->connect(absorption->output("Volume"), graph->output()->input("Volume"));

    Shader shader;
    shader.set_graph(std::move(graph));
    shader.graph->finalize(&scene);
    ASSERT_NE(shader.graph->output()->input("Volume")->link, nullptr);
    EXPECT_EQ(mix->is_linear_operation(), !linked_factor);

    shader.has_volume = true;
    shader.reference();
    Progress progress;
    SVMCompiler compiler(&scene, progress);
    array<int> nodes;
    compiler.compile(&shader, nodes, 0);
    shader.dereference();
    EXPECT_TRUE(shader.has_volume_spatial_varying);
  }
}

CCL_NAMESPACE_END
