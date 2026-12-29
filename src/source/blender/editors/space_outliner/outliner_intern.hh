/* SPDX-FileCopyrightText: 2008 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup spoutliner
 */

#pragma once

#include <memory>
#include <set>
#include "BLI_map.hh"
#include "BLI_vector.hh"

#include "DNA_listBase.h"
#include "DNA_outliner_types.h"

#include "BLI_function_ref.hh"

#include "RNA_types.hh"

/* Needed for `tree_element_cast()`. */
#include "tree/tree_element.hh"

namespace blender {

/* internal exports only */

struct ARegion;
struct Collection;
struct EditBone;
struct ID;
struct LayerCollection;
struct Main;
struct Object;
struct Scene;
struct TreeStoreElem;
struct ViewLayer;
struct bContext;
struct bContextDataResult;
struct bPoseChannel;
struct View2D;
struct wmKeyConfig;
struct wmOperatorType;
struct WorkSpace;

namespace bke::outliner::treehash {
class TreeHash;
}

enum eTreeStoreElem_Flag : short;

namespace ed::outliner {

class AbstractTreeDisplay;
class AbstractTreeElement;

namespace treehash = bke::outliner::treehash;

struct TreeElement;

/* One generation of non-owning links, discarded before freeing any row. */
struct MixarTree {
  struct Group {
    TreeElement *first = nullptr, *icon = nullptr;
    int count = 0, slot = 0;
  };
  Map<TreeElement *, Vector<Group>> groups;
  const LayerCollection *icon_layer = nullptr;
  bool library_rows = false;
  /* Closed icon rows contribute to horizontal scrolling even when offscreen. */
  std::multiset<int> icon_widths;
  unsigned long long generation = 0;
  Map<unsigned int, TreeElement *> objects;
  Vector<TreeElement *> rows;
  Vector<unsigned int> changes;
  struct BaseState {
    unsigned int uid;
    short flags;
  };
  Vector<BaseState> bases;
  const ViewLayer *layer = nullptr;
  unsigned int scene = 0, active = 0;
  bool synced = false, simple = true, sliced = false, layout = false;
  bool selection_redraw = false, value_redraw = false, sort_stable = true;
  int min_width = 0, first = 0, end = 0, top = 0, unit = 0, unit_x = 0, indent = 0;

  void invalidate_layout()
  {
    layout = false;
    sliced = false;
  }
};

bool mixar_uses_newid(const SpaceOutliner &space);
void mixar_index_objects(MixarTree &idx, ListBaseT<TreeElement> &tree);

struct LeafHistory;
struct SpaceOutliner_Runtime {
  std::shared_ptr<LeafHistory> leaves;
  bool rebind = false;
  const char *leaf_refusal = "cold";
  std::unique_ptr<MixarTree> index;
  /** Object to create and manage the tree for a specific display type (View Layers, Scenes,
   * Blender File, etc.). */
  std::unique_ptr<AbstractTreeDisplay> tree_display;

  /* Hash table for tree-store elements, using `(id, type, index)` as key. */
  std::unique_ptr<treehash::TreeHash> tree_hash;

  ListBaseT<ed::outliner::TreeElement> tree = {nullptr, nullptr};

  SpaceOutliner_Runtime() = default;
  /** Used for copying runtime data to a duplicated space. */
  SpaceOutliner_Runtime(const SpaceOutliner_Runtime &);
  ~SpaceOutliner_Runtime() = default;
};

enum TreeElementInsertType {
  TE_INSERT_BEFORE,
  TE_INSERT_AFTER,
  TE_INSERT_INTO,
};

enum TreeTraversalAction {
  /** Continue traversal regularly, don't skip children. */
  TRAVERSE_CONTINUE = 0,
  /** Stop traversal. */
  TRAVERSE_BREAK,
  /** Continue traversal, but skip children of traversed element. */
  TRAVERSE_SKIP_CHILDS,
};

/* #TreeElement::flag */
enum TreeElementFlag {
  TE_ACTIVE = (1 << 0),
  /* Closed items display their children as icon within the row. TE_ICONROW is for
   * these child-items that are visible but only within the row of the closed parent. */
  TE_ICONROW = (1 << 1),
  /** Treat the element as if it had children, e.g. draw an icon to un-collapse it, even if it
   * doesn't. Used where children are lazy-built only if the parent isn't collapsed (see
   * #AbstractTreeDisplay::is_lazy_built()). */
  TE_PRETEND_HAS_CHILDREN = (1 << 2),
  TE_FREE_NAME = (1 << 3),
  TE_DRAGGING = (1 << 4),
  TE_CHILD_NOT_IN_COLLECTION = (1 << 6),
  /* Child elements of the same type in the icon-row are drawn merged as one icon.
   * This flag is set for an element that is part of these merged child icons. */
  TE_ICONROW_MERGED = (1 << 7),
};
ENUM_OPERATORS(TreeElementFlag);

using TreeTraversalFunc = TreeTraversalAction (*)(TreeElement *te, void *customdata);

struct TreeElement {
  TreeElement *next, *prev, *parent;
  TreeElement *previous_occurrence;
  int row_index, row_end, icon_width, creation_index;

  /**
   * The new inheritance based representation of the element (a derived type of base
   * #AbstractTreeElement) that should eventually replace #TreeElement. Step by step, data should
   * be moved to it and operations based on the type should become virtual methods of the class
   * hierarchy.
   */
  std::unique_ptr<AbstractTreeElement> abstract_element;

  ListBaseT<TreeElement> subtree;
  int xs, ys;                /* Do selection. */
  TreeStoreElem *store_elem; /* Element in tree store. */
  TreeElementFlag flag;      /* Flag for non-saved stuff. */
  short index;               /* Index for data arrays. */
  short idcode;              /* From TreeStore id. */
  bool direct_objects;
  short xend;                /* Width of item display, for select. */
  const char *name;
  void *directdata; /* Armature Bones, Base, ... */
};

/* The last eligible occurrence in preorder wins, including closed branches. */
inline TreeElement *mixar_reveal_target(const MixarTree &idx, unsigned int uid)
{
  TreeElement *te = idx.objects.lookup_default(uid, nullptr);
  while (te && ((te->flag & TE_CHILD_NOT_IN_COLLECTION) || !(te->store_elem->flag & TSE_ACTIVE))) {
    te = te->previous_occurrence;
  }
  return te;
}

struct TreeElementIcon {
  ID *drag_id, *drag_parent;
  int icon;
};

#define TREESTORE_ID_TYPE(_id) \
  (ELEM(GS((_id)->name), \
        ID_SCE, \
        ID_LI, \
        ID_OB, \
        ID_ME, \
        ID_CU_LEGACY, \
        ID_MB, \
        ID_NT, \
        ID_MA, \
        ID_TE, \
        ID_IM, \
        ID_LT, \
        ID_LA, \
        ID_CA) || \
   ELEM(GS((_id)->name), \
        ID_KE, \
        ID_WO, \
        ID_SPK, \
        ID_GR, \
        ID_AR, \
        ID_AC, \
        ID_BR, \
        ID_PA, \
        ID_GD_LEGACY, \
        ID_LS, \
        ID_LP, \
        ID_CV, \
        ID_PT, \
        ID_VO, \
        ID_GP) || /* Only in blend-file mode ... :/ */ \
   ELEM(GS((_id)->name), \
        ID_SCR, \
        ID_WM, \
        ID_TXT, \
        ID_VF, \
        ID_SO, \
        ID_CF, \
        ID_PAL, \
        ID_MC, \
        ID_WS, \
        ID_MSK, \
        ID_PC))

enum eOLDrawState {
  OL_DRAWSEL_NONE = 0,   /* inactive (regular black text) */
  OL_DRAWSEL_NORMAL = 1, /* active object (draws white text) */
  OL_DRAWSEL_ACTIVE = 2, /* active obdata (draws a circle around the icon) */
};

enum eOLSetState {
  OL_SETSEL_NONE = 0,   /* don't change the selection state */
  OL_SETSEL_NORMAL = 1, /* select the item */
  OL_SETSEL_EXTEND = 2, /* select the item and extend (also toggles selection) */
};

/* get TreeStoreElem associated with a TreeElement
 * < a: (TreeElement) tree element to find stored element for
 */
#define TREESTORE(a) ((a)->store_elem)

/* size constants */
#define OL_Y_OFFSET 2

#define OL_TOG_USER_BUTS_USERS (UI_UNIT_X * 1.2f + V2D_SCROLL_WIDTH)

#define OL_RNA_COLX (UI_UNIT_X * 15)
#define OL_RNA_COL_SIZEX (UI_UNIT_X * 7.5f)
#define OL_RNA_COL_SPACEX (UI_UNIT_X * 2.5f)

/* The outliner display modes that support the filter system.
 * NOTE: keep it synced with `space_outliner.py`. */
#define SUPPORT_FILTER_OUTLINER(space_outliner_) \
  (ELEM((space_outliner_)->outlinevis, SO_VIEW_LAYER, SO_OVERRIDES_LIBRARY))

/* Outliner Searching --
 *
 * Are we looking for something in the outliner?
 * If so finding matches in child items makes it more useful
 *
 * - We want to flag parents to act as being open to filter child matches
 * - and also flag matches so we can highlight them
 * - Flags are stored in TreeStoreElem->flag
 * - Flag options defined in DNA_outliner_types.h
 * - SO_SEARCH_RECURSIVE defined in DNA_space_types.h
 *
 * - NOT in data-blocks view - searching all data-blocks takes way too long
 *   to be useful
 * - not searching into RNA items helps but isn't the complete solution
 */

#define SEARCHING_OUTLINER(sov) ((sov)->search_flags & SO_SEARCH_RECURSIVE)

/* is the current element open? if so we also show children */
#define TSELEM_OPEN(telm, sv) \
  (CHECK_TYPE_INLINE(telm, TreeStoreElem *), \
   (((telm)->flag & TSE_CLOSED) == 0 || \
    (SEARCHING_OUTLINER(sv) && ((telm)->flag & TSE_CHILDSEARCH))))

/**
 * Container to avoid passing around these variables to many functions.
 * Also so we can have one place to assign these variables.
 */
struct TreeViewContext {
  /* Workspace. */
  WorkSpace *workspace;

  Main *bmain;

  /* Scene level. */
  Scene *scene;
  ViewLayer *view_layer;
  LayerCollection *layer_collection;

  /* Object level. */
  /** Avoid `BKE_view_layer_active_object_get` everywhere. */
  Object *obact;
  Object *ob_edit;
  /**
   * The pose object may not be the active object (when in weight paint mode).
   * Checking this in draw loops isn't efficient, so set only once. */
  Object *ob_pose;
};

enum TreeItemSelectAction {
  OL_ITEM_DESELECT = 0,           /* Deselect the item */
  OL_ITEM_SELECT = (1 << 0),      /* Select the item */
  OL_ITEM_SELECT_DATA = (1 << 1), /* Select object data */
  OL_ITEM_ACTIVATE = (1 << 2),    /* Activate the item */
  OL_ITEM_EXTEND = (1 << 3),      /* Extend the current selection */
  OL_ITEM_RECURSIVE = (1 << 4),   /* Select recursively */
};

/* `outliner_tree.cc` */

void outliner_free_tree(ListBaseT<TreeElement> *tree);
void outliner_cleanup_tree(SpaceOutliner *space_outliner);
/**
 * Free \a element and its sub-tree and remove its link in \a parent_subtree.
 *
 * \note Does not remove the #TreeStoreElem of \a element!
 * \param parent_subtree: Sub-tree of the parent element, so the list containing \a element.
 */
void outliner_free_tree_element(TreeElement *element, ListBaseT<TreeElement> *parent_subtree);

/**
 * Main entry point for building the tree data-structure that the outliner represents.
 */
void outliner_build_tree(Main *mainvar,
                         WorkSpace *workspace,
                         Scene *scene,
                         ViewLayer *view_layer,
                         SpaceOutliner *space_outliner,
                         ARegion *region);

TreeElement *outliner_add_collection_recursive(AbstractTreeDisplay &tree_display,
                                               SpaceOutliner *space_outliner,
                                               Collection *collection,
                                               TreeElement *ten);

bool outliner_requires_rebuild_on_select_or_active_change(const SpaceOutliner *space_outliner);

struct IDsSelectedData {
  ListBaseT<LinkData> selected_array;
};

#include "outliner_intern_api.inc"
