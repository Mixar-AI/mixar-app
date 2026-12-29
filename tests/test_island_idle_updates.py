# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the message expiry timer and the open picker's refresh in isolation."""

from test_outliner_delta import B, function, run_cpp

ISLAND = B / 'editors/space_agent_bubble'


def test_idle_feedback_expiry(tmp_path):
    src = (ISLAND / 'agent_ui_pane_kit_feedback.cc').read_text()
    assert 'schedule_message_expiry(now);' in function(src, 'bool pane_report_line_draw(')
    timer = function(src, 'double expire_pane_message(')
    schedule = function(src, 'void schedule_message_expiry(')
    run_cpp(tmp_path, r'''
#include <cassert>
#include <cstdint>
#include <vector>
struct ScrArea { int spacetype, calls = 0; };
enum { SPACE_AGENT_BUBBLE = 1 };
struct bScreen { std::vector<ScrArea> areabase; };
struct wmWindow { bScreen *screen; };
struct wmWindowManager { std::vector<wmWindow> windows; };
struct Main { std::vector<wmWindowManager> wm; } *G_MAIN = nullptr;
bScreen *WM_window_get_active_screen(wmWindow *win) { return win->screen; }
void ED_area_tag_redraw(ScrArea *area) { ++area->calls; }
double now = 1.0, g_msg_stamp = now;
bool g_msg_stamp_valid = true;
constexpr double PANE_MSG_TTL_S = 5.0;
double BLI_time_now_seconds() { return now; }
double (*callback)(uintptr_t, void *) = nullptr;
bool BLI_timer_is_registered(uintptr_t) { return callback != nullptr; }
void BLI_timer_register(uintptr_t, decltype(callback) fn, void *data, void *, double delay,
                        bool persistent) {
  assert(!callback && !data && !persistent && delay == 5.0);
  callback = fn;
}
''' + timer + '\n' + schedule + r'''
int main() {
  Main main_data;
  G_MAIN = &main_data;
  bScreen screen{{{0}, {1}}};
  auto &windows = main_data.wm.emplace_back().windows;
  windows.push_back({nullptr});
  for (int i = 0; i < 90; ++i) schedule_message_expiry(now);
  assert(callback);
  now = g_msg_stamp = 4.0;
  schedule_message_expiry(now);
  now = 6.0;
  assert(callback(0, nullptr) == 3.0 && g_msg_stamp_valid);
  windows.push_back({&screen});
  now = 9.0;
  assert(callback(0, nullptr) < 0 && !g_msg_stamp_valid);
  assert(screen.areabase[1].calls == 1 && screen.areabase[0].calls == 0);
  G_MAIN = nullptr;
  g_msg_stamp_valid = true;
  assert(callback(0, nullptr) < 0);
}
''')


def test_picker_disabled_reason_changes_without_a_poll_result_change(tmp_path):
    src = (ISLAND / 'agent_ui_model_card_data.cc').read_text()
    refresh = function(src, 'bool refresh(bContext *C, State &state, const bool force)')
    run_cpp(tmp_path, r'''
#include <cassert>
#include <string>
#include <vector>
#define IFACE_(x) (x)
constexpr double POLL_SECONDS = .1;
constexpr char RS = 30, FS = 31;
struct Source {
  const char *pick_op = "", *tabs_prop = "", *rows_prop = "", *current_prop = "";
  const char *state_prop = "state", *gate_busy = "saving", *gate_other = "running";
};
struct Tab { std::string id,b,c,d,e; bool enabled; std::string action; };
struct Row { std::string a,b,c,d,e,f,g; bool h,i; };
struct State {
  Source *src;
  std::string raw_tabs, raw_rows, source, gate_text, tab;
  bool gated = false;
  double polled_at = 0;
  std::vector<Tab> tabs;
  std::vector<Row> rows;
};
struct wmWindowManager {};
struct bContext {};
struct wmOperatorType {};
namespace wm {enum class OpCallContext {InvokeDefault};}
double now = 0.0;
std::string status = "BUSY", painted;
int rebuilt = 0;
double BLI_time_now_seconds() {return now;}
wmWindowManager *CTX_wm_manager(bContext *) {return nullptr;}
wmOperatorType *WM_operatortype_find(const char *, bool) {static wmOperatorType op; return &op;}
bool WM_operator_poll_context(bContext *, wmOperatorType *, wm::OpCallContext) {return false;}
std::string wm_string(wmWindowManager *, const std::string &key) {return key=="state"?status:"";}
int tab_index(const State &, const std::string &) {return -1;}
std::vector<std::string> split(const std::string &, char) {return {};}
void rebuild_lines(State &s) {painted = s.gate_text; ++rebuilt;}
''' + refresh + r'''
int main() {
  Source src;
  State state{&src};
  assert(refresh(nullptr,state,true) && painted == "saving");
  status = "OK";
  now = .2;
  assert(refresh(nullptr,state,false) && painted == "running" && state.gated);
  for (int i=0; i<100; ++i) {
    now += .5;
    assert(!refresh(nullptr,state,false));
  }
  assert(rebuilt == 2);
}
''')
