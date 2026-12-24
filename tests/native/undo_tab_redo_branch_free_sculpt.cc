// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: GPL-2.0-or-later
// Minimal undo stack around the actual undosys_tab_redo_branch_free_sculpt
// definition (mixar-backend#2319).
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <map>
#include <string>
#include <vector>

struct UndoType { const char *identifier; };
struct UndoStep {
  UndoStep *prev = nullptr, *next = nullptr;
  const UndoType *type = nullptr;
  uint32_t mixar_tab_uid = 0;
  bool skip = false;
  std::string name;
};
struct StepList {
  UndoStep *first = nullptr, *last = nullptr;
  template<typename T> T *last_as() const { return last; }
};
struct UndoStack {
  StepList steps;
  UndoStep *step_active = nullptr;
  std::map<uint32_t, UndoStep *> cursors;
};

constexpr uint32_t UNDO_TAB_DOCUMENT = 0;
static const UndoType SCULPT{"SCULPT"}, MEMFILE{"GLOBAL_UNDO"}, IMAGE{"IMAGE"};
const UndoType *BKE_UNDOSYS_TYPE_SCULPT = &SCULPT;

static std::vector<std::string> freed;

/* As the kernel's: the tab's cursor entry, else its newest step at or below the active one. */
UndoStep *BKE_undosys_tab_cursor(UndoStack *ustack, const uint32_t tab_uid)
{
  auto it = ustack->cursors.find(tab_uid);
  if (it != ustack->cursors.end()) {
    return it->second;
  }
  for (UndoStep *us = ustack->step_active; us != nullptr; us = us->prev) {
    if (!us->skip && us->mixar_tab_uid == tab_uid) {
      return us;
    }
  }
  return nullptr;
}

static void undosys_step_free_and_unlink(UndoStack *ustack, UndoStep *us)
{
  assert(us != ustack->step_active); /* The active step is moved off a step before it is freed. */
  freed.push_back(us->name);
  (us->prev ? us->prev->next : ustack->steps.first) = us->next;
  (us->next ? us->next->prev : ustack->steps.last) = us->prev;
  delete us;
}

// PRODUCTION_FUNCTION

static UndoStep *push(UndoStack &stack, const char *name, const UndoType &type, uint32_t tab, bool skip = false)
{
  UndoStep *us = new UndoStep;
  us->name = name;
  us->type = &type;
  us->mixar_tab_uid = tab;
  us->skip = skip;
  us->prev = stack.steps.last;
  (stack.steps.last ? stack.steps.last->next : stack.steps.first) = us;
  stack.steps.last = us;
  stack.step_active = us;
  return us;
}

static std::string order(const UndoStack &stack)
{
  std::string out;
  for (const UndoStep *us = stack.steps.first; us; us = us->next) {
    out += us->name + " ";
  }
  return out;
}

static std::string joined()
{
  std::string out;
  for (const std::string &name : freed) {
    out += name + " ";
  }
  return out;
}

#define CHECK(cond) \
  if (!(cond)) { \
    std::printf("FAILED %s: %s (freed '%s', stack '%s')\n", scenario.c_str(), #cond, joined().c_str(), order(stack).c_str()); \
    return 1; \
  }

int main(int argc, char **argv)
{
  assert(argc == 2);
  const std::string scenario = argv[1];
  UndoStack stack;
  const uint32_t T = 7, U = 9;
  push(stack, "M0", MEMFILE, T);
  UndoStep *a = push(stack, "A", SCULPT, T);

  if (scenario == "stroke_after_undo") {
    /* A, B, undo: the tab stands on A, the stack's active step is still B. */
    push(stack, "B", SCULPT, T);
    stack.cursors[T] = a;
    undosys_tab_redo_branch_free_sculpt(&stack, T);
    CHECK(joined() == "B ");
    CHECK(order(stack) == "M0 A ");
    CHECK(stack.step_active == a);
  }
  else if (scenario == "newest_first") {
    /* Each BMLog entry must be the last of its log when dropped. */
    push(stack, "B", SCULPT, T);
    push(stack, "Mt", MEMFILE, T);
    push(stack, "C", SCULPT, T);
    push(stack, "End", SCULPT, T, true); /* Dyntopo disable: a skip step with a memfile after it. */
    UndoStep *m = push(stack, "Mend", MEMFILE, T);
    stack.cursors[T] = a;
    undosys_tab_redo_branch_free_sculpt(&stack, T);
    CHECK(joined() == "End C B ");
    CHECK(order(stack) == "M0 A Mt Mend ");
    CHECK(stack.step_active == m);
  }
  else if (scenario == "other_tabs_stay") {
    push(stack, "Ub", SCULPT, U);
    push(stack, "B", SCULPT, T);
    UndoStep *u = push(stack, "Uc", SCULPT, U);
    push(stack, "Img", IMAGE, T);
    stack.cursors[T] = a;
    stack.step_active = u;
    undosys_tab_redo_branch_free_sculpt(&stack, T);
    CHECK(joined() == "B ");
    CHECK(order(stack) == "M0 A Ub Uc Img ");
    CHECK(stack.step_active == u);
  }
  else if (scenario == "at_top") {
    /* No cursor entry: the tab stands on its newest step, nothing is a redo branch. */
    UndoStep *b = push(stack, "B", SCULPT, T);
    undosys_tab_redo_branch_free_sculpt(&stack, T);
    CHECK(freed.empty());
    CHECK(stack.step_active == b);
  }
  else if (scenario == "active_not_left_on_skip") {
    /* The active step moves below skip steps, as BKE_undosys_stack_clear_active does. */
    UndoStep *u = push(stack, "Ua", MEMFILE, U);
    push(stack, "Dead", MEMFILE, UNDO_TAB_DOCUMENT, true);
    push(stack, "B", SCULPT, T);
    stack.cursors[T] = a;
    undosys_tab_redo_branch_free_sculpt(&stack, T);
    CHECK(joined() == "B ");
    CHECK(stack.step_active == u);
  }
  else if (scenario == "document") {
    push(stack, "B", SCULPT, UNDO_TAB_DOCUMENT);
    undosys_tab_redo_branch_free_sculpt(&stack, UNDO_TAB_DOCUMENT);
    CHECK(freed.empty());
  }
  else {
    return 2;
  }
  return 0;
}
