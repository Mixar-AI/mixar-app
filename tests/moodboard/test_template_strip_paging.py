# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Execute the node-template strip's arrow paging maths without a Blender build."""

from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPACE_MIXIE = ROOT / "src/source/blender/editors/space_mixie"

HARNESS = r'''
#include "mixie_moodboard_template_strip_paging.hh"
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <vector>
using namespace blender::ed::mixie;

static int failures = 0;
#define CHECK(cond, ...) \
  do { \
    if (!(cond)) { \
      std::printf("FAIL line %d: ", __LINE__); \
      std::printf(__VA_ARGS__); \
      std::printf("\n"); \
      failures++; \
    } \
  } while (0)

/* Clear of the arrows and the fades that show at `scroll`. A button wider
 * than that slot cannot be: it only has to show the edge it arrived by
 * (its start when paging forward, its end when paging back). */
static bool fully_visible(const TemplateStripPaging &s,
                          float scroll,
                          std::pair<float, float> e,
                          int direction = 1)
{
  const float arrow = s.arrow_w + s.gap;
  float l = s.strip_xmin, r = s.strip_xmax;
  if (template_strip_prev_shows(scroll)) {
    l += arrow + s.fade_w;
  }
  if (template_strip_next_shows(scroll, s.scroll_max)) {
    r -= arrow + s.fade_w;
  }
  if (e.second - e.first > r - l) {
    return direction > 0 ? e.first - scroll >= l - 0.5f && e.first - scroll < r :
                           e.second - scroll <= r + 0.5f && e.second - scroll > l;
  }
  return e.first - scroll >= l - 0.5f && e.second - scroll <= r + 0.5f;
}

/* The arrows' own clip edge: a button past it is not fully drawn. */
static float clip_r(const TemplateStripPaging &s)
{
  return s.strip_xmax -
         (template_strip_next_shows(s.scroll, s.scroll_max) ? s.arrow_w + s.gap : 0.0f);
}

static float clip_l(const TemplateStripPaging &s)
{
  return s.strip_xmin + (template_strip_prev_shows(s.scroll) ? s.arrow_w + s.gap : 0.0f);
}

static TemplateStripPaging strip(float width, std::vector<float> widths, float unit)
{
  TemplateStripPaging s;
  s.strip_xmin = 0.0f;
  s.strip_xmax = width;
  s.arrow_w = 1.6f * unit;
  s.gap = 0.4f * unit;
  s.fade_w = 2.0f * unit;
  float x = 0.0f;
  for (const float w : widths) {
    s.edges.emplace_back(x, x + w);
    x += w + 0.4f * unit;
  }
  s.scroll_max = std::max(0.0f, s.edges.back().second - width);
  return s;
}

/* Page every way through the strip, checking each step. */
static void walk(TemplateStripPaging s, const char *name)
{
  s.scroll = 0.0f;
  int pages = 0;
  while (template_strip_next_shows(s.scroll, s.scroll_max) && pages < 50) {
    const std::pair<float, float> *cut = nullptr;
    for (const auto &e : s.edges) {
      if (e.second - s.scroll > clip_r(s) + 1.0f) {
        cut = &e;
        break;
      }
    }
    const float target = template_strip_page_target(s, 1);
    CHECK(target > s.scroll + 1.0f, "%s fwd from %.1f: no progress (%.1f)", name, s.scroll,
          target);
    if (cut) {
      /* At the end the strip is right-aligned: an over-wide last button shows its end. */
      CHECK(fully_visible(s, target, *cut, target == s.scroll_max ? -1 : 1),
            "%s fwd from %.1f to %.1f: cut button [%.1f, %.1f] not fully visible", name,
            s.scroll, target, cut->first, cut->second);
    }
    s.scroll = target;
    pages++;
  }
  CHECK(std::fabs(s.scroll - s.scroll_max) < 0.01f, "%s: forward paging stopped at %.1f of %.1f",
        name, s.scroll, s.scroll_max);
  CHECK(fully_visible(s, s.scroll, s.edges.back(), -1), "%s: last button cut at the end", name);
  pages = 0;
  while (template_strip_prev_shows(s.scroll) && pages < 50) {
    const std::pair<float, float> *cut = nullptr;
    for (auto it = s.edges.rbegin(); it != s.edges.rend(); ++it) {
      if (it->first - s.scroll < clip_l(s) - 1.0f) {
        cut = &*it;
        break;
      }
    }
    const float target = template_strip_page_target(s, -1);
    CHECK(target < s.scroll - 1.0f, "%s back from %.1f: no progress (%.1f)", name, s.scroll,
          target);
    if (cut) {
      CHECK(fully_visible(s, target, *cut, -1),
            "%s back from %.1f to %.1f: cut button [%.1f, %.1f] not fully visible", name,
            s.scroll, target, cut->first, cut->second);
    }
    s.scroll = target;
    pages++;
  }
  CHECK(s.scroll == 0.0f, "%s: back paging stopped at %.1f", name, s.scroll);
}

int main()
{
  /* The narrow Zen drawer: the second button is fully drawn but runs into the
   * fade, "Add Mesh" is cut by the forward arrow. The first page must bring
   * "Add Mesh" fully into view, not nudge the second button clear of the fade. */
  TemplateStripPaging zen = strip(360.0f, {109.0f, 183.0f, 110.0f, 110.0f, 200.0f}, 20.0f);
  const auto add_mesh = zen.edges[2];
  CHECK(add_mesh.second > clip_r(zen) + 1.0f, "fixture: Add Mesh must start cut");
  CHECK(zen.edges[1].second <= clip_r(zen), "fixture: the second button must be fully drawn");
  const float first = template_strip_page_target(zen, 1);
  CHECK(first - zen.scroll > 100.0f, "first page moved only %.1f px", first - zen.scroll);
  CHECK(fully_visible(zen, first, add_mesh), "Add Mesh still cut after the first page (%.1f)",
        first);

  /* Middle page, both arrows: forward and back each reveal the cut button. */
  zen.scroll = first;
  const float second = template_strip_page_target(zen, 1);
  CHECK(second > first, "middle page did not advance");
  zen.scroll = second;
  const float back = template_strip_page_target(zen, -1);
  CHECK(back < second, "back page did not retreat");

  /* End page: lands on scroll_max, where the forward arrow and fade go away. */
  zen.scroll = zen.scroll_max - 30.0f;
  CHECK(template_strip_page_target(zen, 1) == zen.scroll_max, "end page missed scroll_max");
  /* Start page: back from near the start lands on 0 with no back arrow. */
  zen.scroll = 25.0f;
  CHECK(template_strip_page_target(zen, -1) == 0.0f, "start page missed 0");

  /* Scales 1.0 / 1.5 / 2.0, drawer widths from narrow to wide. */
  for (const float unit : {20.0f, 30.0f, 40.0f}) {
    for (float width = 12.0f * unit; width <= 40.0f * unit; width += 0.7f * unit) {
      const float k = unit / 20.0f;
      TemplateStripPaging s = strip(
          width, {109.0f * k, 96.0f * k, 110.0f * k, 92.0f * k, 190.0f * k}, unit);
      if (s.scroll_max <= 0.0f) {
        continue;
      }
      char name[64];
      std::snprintf(name, sizeof(name), "unit %.0f width %.0f", unit, width);
      walk(s, name);
    }
  }
  return failures ? 1 : 0;
}
'''


def test_template_strip_paging_maths(tmp_path):
    compiler = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
    if not compiler:
        pytest.skip('A C++ compiler is required for the native paging regression')
    source = tmp_path / 'paging.cc'
    source.write_text(HARNESS)
    binary = tmp_path / 'paging'
    built = subprocess.run([compiler, '-std=c++17', '-I', str(SPACE_MIXIE), str(source),
                            '-o', str(binary)], capture_output=True, text=True)
    assert built.returncode == 0, built.stdout + built.stderr
    executed = subprocess.run([str(binary)], capture_output=True, text=True)
    assert executed.returncode == 0, executed.stdout[:4000] + executed.stderr


def test_strip_pages_through_the_shared_maths():
    source = (SPACE_MIXIE / "mixie_moodboard_template_strip.cc").read_text(encoding="utf-8")
    assert '#include "mixie_moodboard_template_strip_paging.hh"' in source
    assert "return template_strip_page_target(paging, direction);" in source
    assert "state.prev = template_strip_prev_shows(state.scroll);" in source
