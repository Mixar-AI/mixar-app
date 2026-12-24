# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Stale key-map references given to the key-map API: no window, no backend, no credits.

    Mixar --background --factory-startup --python-exit-code 1 -P tests/qa/stale_keymap_e2e.py

Exit code 0 and a ``stale_keymap_e2e: PASS`` line mean every check held; the first
check that fails raises, which ends the process with exit code 1.

A script keeps its ``KeyMap`` / ``KeyMapItem`` references for as long as it
likes, and only the reference used for a removal is invalidated. An add-on whose
key-map (or item) was removed through ANOTHER reference therefore still calls
``km.keymap_items.remove(kmi)`` from ``unregister`` with pointers to freed
memory. The ``rna_wm_api.cc`` overlay (``MIXAR-STALE-KEYMAP``) compares
addresses against what the key configurations and the preferences still own
before it reads anything, and refuses with a RuntimeError whose text takes
nothing from the refused pointer.

What is replayed (the first two over ``ROUNDS`` rounds, with ``CHURN`` key-maps
and items allocated in between so that freed blocks are handed out again):

- stale item, live key-map: the item goes through ``km.keymap_items[-1]``, then
  the kept reference is removed. The refusal must not name an item (without the
  checks the error carries the idname of whichever item lives there by then);
- stale key-map: the key-map goes through ``kc.keymaps[name]``, then the kept
  references are used for a removal (without the checks an unrelated item is
  removed and the call succeeds), for ``kc.keymaps.remove`` and for every other
  call that takes a key-map;
- a key configuration removed through another reference;
- the preferences (user) key configuration: items edited, restored and removed
  by valid calls, and references to the items a rebuild freed;
- valid calls behave as before, and thousands of hotkeys are added and removed
  within ``BUDGET_S`` per call.

Addresses are all these checks have. When a NEWER key-map or item occupies the
address of a freed one, the reference is owned again and the call acts on the
newer data: no check can tell the two apart. The replays therefore decide what
to expect from ``as_pointer()`` (which reads nothing): a key-map of this test
that took the stale address is removed first, so the address is unowned, and a
stale item is only probed while no live item has its address. ``reused`` in the
summary counts how often the allocator handed an address out again.
"""
import json
import sys
import time

import bpy

PREFIX = "QA stale"
ROUNDS = 12
CHURN = 400
QA_OP = "wm.search_menu"
CHURN_OP = "wm.save_mainfile"
# A key-map of the default key configuration, so add-on items reach the user's.
PREFS_KEYMAP = ("Window", 'EMPTY', 'WINDOW')
PREFS_TYPE = 'F19'
PREFS_ITEMS = 64
PREFS_PROBES = 32
BULK_KEYMAPS = 4
BULK_ITEMS = 1500
BUDGET_S = 200e-6

KEYMAP_GONE = "KeyMap has been removed"
ITEM_GONE = "KeyMapItem has been removed"
KEYCONFIG_GONE = "KeyConfig has been removed"
ITEM_NOT_FOUND = "KeyMapItem not found in KeyMap"
KEYMAP_NOT_FOUND = "KeyMap not found in KeyConfig"
KEYCONFIG_NOT_FOUND = "KeyConfig not found"
# Names read through a stale pointer: the operator of some other item, or a quoted name.
ITEM_NAMES = ("KeyMapItem '", "WM_OT_")

stats = {"reused": {"item": 0, "keymap": 0}, "conclusive": {"item": 0, "keymap": 0, "preferences": 0}, "notes": {}}


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def refused(label, call, expect, banned=()):
    """`call` must raise a RuntimeError that carries `expect` and none of `banned`."""
    try:
        result = call()
    except RuntimeError as exc:
        text = str(exc)
        check(expect in text, f"{label}: expected {expect!r} in the error, got {text!r}")
        for name in banned:
            check(name not in text, f"{label}: the error names {name!r}, read through the stale reference: {text!r}")
        return text
    except Exception as exc:  # noqa: BLE001 - any other error is the wrong refusal
        raise AssertionError(f"{label}: raised {type(exc).__name__} ({exc}), expected RuntimeError") from exc
    # No repr of `result`: it may itself point at freed memory.
    raise AssertionError(f"{label}: the stale reference was accepted (returned a {type(result).__name__})")


def gone(label, read):
    """The reference used for a valid removal is invalidated, as it always was."""
    try:
        read()
    except ReferenceError:
        return
    raise AssertionError(f"{label}: the reference used for the removal still reads")


def keymap_addresses(wm):
    return {km.as_pointer() for kc in wm.keyconfigs for km in kc.keymaps}


def item_addresses(wm):
    return {kmi.as_pointer() for kc in wm.keyconfigs for km in kc.keymaps for kmi in km.keymap_items}


def churn(kc, tag):
    """Key-maps and items allocated after a removal, so freed blocks are handed out again."""
    made = []
    for index in range(CHURN):
        km = kc.keymaps.new(name=f"{PREFIX} fill {tag} {index}", space_type='EMPTY')
        km.keymap_items.new(CHURN_OP, 'F14', 'PRESS')
        made.append(km)
    return made


def drop(kc, keymaps):
    for km in keymaps:
        kc.keymaps.remove(km)


def valid_calls(wm, kc):
    name = f"{PREFIX} valid"
    km = kc.keymaps.new(name=name, space_type='EMPTY')
    check(km.name == name and kc.keymaps.new(name=name, space_type='EMPTY').as_pointer() == km.as_pointer(),
          "keymaps.new must return the key-map of that name")
    first = km.keymap_items.new(QA_OP, 'F13', 'PRESS')
    head = km.keymap_items.new(QA_OP, 'F14', 'PRESS', head=True)
    check([kmi.type for kmi in km.keymap_items] == ['F14', 'F13'], "keymap_items.new(head=True) must add at the start")
    check(km.keymap_items.from_id(first.id).as_pointer() == first.as_pointer(), "keymap_items.from_id")
    found = km.keymap_items.find_from_operator(QA_OP)
    check(found is not None and found.as_pointer() == head.as_pointer(), "keymap_items.find_from_operator")
    copy = km.keymap_items.new_from_item(first)
    other = kc.keymaps.new(name=f"{PREFIX} valid 2", space_type='EMPTY')
    across = other.keymap_items.new_from_item(head)
    check(copy.type == 'F13' and across.type == 'F14' and across.idname == QA_OP, "keymap_items.new_from_item")
    check(first.compare(copy) and not first.compare(head), "KeyMapItem.compare")
    check("F13" in first.to_string(), "KeyMapItem.to_string")
    check(kc.keymaps.find(name, space_type='EMPTY', region_type='WINDOW').as_pointer() == km.as_pointer(),
          "keymaps.find")
    check(kc.keymaps.find_match(km).as_pointer() == km.as_pointer(), "keymaps.find_match")
    check(km.active().as_pointer() == km.as_pointer(), "KeyMap.active without a user key-map is the key-map itself")
    km.restore_to_default()
    modal = wm.keyconfigs.default.keymaps.find_modal("TRANSFORM_OT_translate")
    stats["notes"]["find_modal"] = modal is not None and bool(modal.is_modal)
    check(kc.keymaps.find_modal("WM_OT_search_menu") is None, "keymaps.find_modal of a non-modal operator")

    km.keymap_items.remove(copy)
    gone("keymap_items.remove", lambda: copy.type)
    check([kmi.as_pointer() for kmi in km.keymap_items] == [head.as_pointer(), first.as_pointer()],
          "keymap_items.remove must remove that item only")
    kc.keymaps.remove(other)
    gone("keymaps.remove", lambda: other.name)
    check(kc.keymaps.find(f"{PREFIX} valid 2", space_type='EMPTY', region_type='WINDOW') is None, "keymaps.remove")
    kc.keymaps.remove(km)


def stale_item(wm, kc):
    """The item is removed through another reference; its key-map stays."""
    for index in range(ROUNDS):
        km = kc.keymaps.new(name=f"{PREFIX} item {index}", space_type='EMPTY')
        kept = km.keymap_items.new(QA_OP, 'F13', 'PRESS')
        kmi = km.keymap_items.new(QA_OP, 'F15', 'PRESS')
        address = kmi.as_pointer()
        other = km.keymap_items[-1]
        check(other.as_pointer() == address, "keymap_items[-1] must be the item added last")
        km.keymap_items.remove(other)
        fill = churn(kc, f"i{index}")
        stats["reused"]["item"] += address in {i.as_pointer() for f in fill for i in f.keymap_items}

        text = refused("stale item: keymap_items.remove", lambda: km.keymap_items.remove(kmi), ITEM_NOT_FOUND,
                       banned=ITEM_NAMES)
        check(km.name in text, f"the refusal should name the key-map that was searched: {text!r}")
        check([i.as_pointer() for i in km.keymap_items] == [kept.as_pointer()],
              "the refused removal changed the key-map")
        check(all(len(f.keymap_items) == 1 for f in fill), "the refused removal took an item of another key-map")

        drop(kc, fill)
        # Only while no live item has the address: one that does is a valid argument.
        if address not in item_addresses(wm):
            stats["conclusive"]["item"] += 1
            refused("stale item: restore_item_to_default", lambda: km.restore_item_to_default(kmi), ITEM_GONE)
            refused("stale item: new_from_item", lambda: km.keymap_items.new_from_item(kmi), ITEM_GONE)
            refused("stale item: to_string", lambda: kmi.to_string(), ITEM_GONE)
            refused("stale item: compare (self)", lambda: kmi.compare(kept), ITEM_GONE)
            refused("stale item: compare (argument)", lambda: kept.compare(kmi), ITEM_GONE)
            check(len(km.keymap_items) == 1, "a refused call added or removed an item")
        kc.keymaps.remove(km)


def stale_keymap(wm, kc):
    """The key-map is removed through another reference; `km` and `kmi` are kept."""
    anchor = kc.keymaps.new(name=f"{PREFIX} anchor", space_type='EMPTY')
    live = anchor.keymap_items.new(QA_OP, 'F13', 'PRESS')
    for index in range(ROUNDS):
        name = f"{PREFIX} keymap {index}"
        km = kc.keymaps.new(name=name, space_type='EMPTY')
        kmi = km.keymap_items.new(QA_OP, 'F13', 'PRESS')
        address, item_address = km.as_pointer(), kmi.as_pointer()
        kc.keymaps.remove(kc.keymaps[name])
        fill = churn(kc, f"k{index}")
        # A newer key-map at the same address is owned again, and a call through `km` would act
        # on it. Remove it (a valid call), so the address belongs to no key-map.
        squatters = [f for f in fill if f.as_pointer() == address]
        stats["reused"]["keymap"] += bool(squatters)
        fill = [f for f in fill if f.as_pointer() != address]
        drop(kc, squatters)
        if address in keymap_addresses(wm):
            drop(kc, fill)
            continue
        stats["conclusive"]["keymap"] += 1
        items = sum(len(f.keymap_items) for f in fill)

        refused("stale key-map: keymap_items.remove", lambda: km.keymap_items.remove(kmi), KEYMAP_GONE,
                banned=ITEM_NAMES)
        refused("stale key-map: keymaps.remove", lambda: kc.keymaps.remove(km), KEYMAP_NOT_FOUND, banned=("KeyMap '",))
        for label, call in (
                ("keymap_items.new", lambda: km.keymap_items.new(QA_OP, 'F16', 'PRESS')),
                ("keymap_items.new_modal", lambda: km.keymap_items.new_modal("CANCEL", 'F16', 'PRESS')),
                ("keymap_items.new_from_item", lambda: km.keymap_items.new_from_item(live)),
                ("keymap_items.from_id", lambda: km.keymap_items.from_id(1)),
                ("keymap_items.find_from_operator", lambda: km.keymap_items.find_from_operator(QA_OP)),
                ("keymap_items.find_match (self)", lambda: km.keymap_items.find_match(anchor, live)),
                ("keymap_items.find_match (argument)", lambda: anchor.keymap_items.find_match(km, live)),
                ("active", lambda: km.active()),
                ("restore_to_default", lambda: km.restore_to_default()),
                ("restore_item_to_default", lambda: km.restore_item_to_default(live)),
                ("keymaps.find_match", lambda: kc.keymaps.find_match(km)),
        ):
            refused(f"stale key-map: {label}", call, KEYMAP_GONE)
        check(sum(len(f.keymap_items) for f in fill) == items and len(anchor.keymap_items) == 1,
              "a refused call changed another key-map")

        drop(kc, fill)
        if item_address not in item_addresses(wm):
            refused("item of a removed key-map: to_string", lambda: kmi.to_string(), ITEM_GONE)
            refused("item of a removed key-map: new_from_item", lambda: anchor.keymap_items.new_from_item(kmi),
                    ITEM_GONE)
            check(len(anchor.keymap_items) == 1, "a refused call added an item")
    kc.keymaps.remove(anchor)
    check(stats["conclusive"]["keymap"] > 0, "every round left another key-map at the stale address")


def stale_keyconfig(wm):
    name = f"{PREFIX} keyconfig"
    held = wm.keyconfigs.new(name)
    held_km = held.keymaps.new(name=f"{PREFIX} in keyconfig", space_type='EMPTY')
    wm.keyconfigs.remove(wm.keyconfigs[name])
    for label, call in (
            ("keymaps.new", lambda: held.keymaps.new(name=f"{PREFIX} late", space_type='EMPTY')),
            ("keymaps.find", lambda: held.keymaps.find(f"{PREFIX} in keyconfig")),
            ("keymaps.find_match", lambda: held.keymaps.find_match(held_km)),
            ("keymaps.remove", lambda: held.keymaps.remove(held_km)),
            ("keymaps.clear", lambda: held.keymaps.clear()),
    ):
        refused(f"stale key configuration: {label}", call, KEYCONFIG_GONE)
    refused("stale key configuration: keyconfigs.remove", lambda: wm.keyconfigs.remove(held), KEYCONFIG_NOT_FOUND,
            banned=("KeyConfig '",))
    refused("key-map of a removed key configuration", lambda: held_km.keymap_items.new(QA_OP, 'F13', 'PRESS'),
            KEYMAP_GONE)


def preferences_keymaps(wm, kc):
    """The user key configuration: what the Keymap preferences show and edit."""
    user = wm.keyconfigs.user
    name, space, region = PREFS_KEYMAP
    existed = kc.keymaps.find(name, space_type=space, region_type=region) is not None
    addon_km = kc.keymaps.new(name=name, space_type=space, region_type=region)
    owned = [addon_km.keymap_items.new(QA_OP, PREFS_TYPE, 'PRESS') for _ in range(PREFS_ITEMS)]
    wm.keyconfigs.update()

    def user_keymap():
        km = user.keymaps.find(name, space_type=space, region_type=region)
        check(km is not None, f"the user key configuration has no {name!r} key-map")
        return km

    def ours(km):
        return [kmi for kmi in km.keymap_items if kmi.idname == QA_OP and kmi.type == PREFS_TYPE]

    km = user_keymap()
    check(len(ours(km)) == PREFS_ITEMS, "the add-on items did not reach the user key-map")
    check(addon_km.active().as_pointer() == km.as_pointer(), "KeyMap.active must return the user key-map")
    check(user.keymaps.find_match(addon_km).as_pointer() == km.as_pointer(), "keymaps.find_match (user)")
    match = km.keymap_items.find_match(addon_km, owned[0])
    stats["notes"]["find_match"] = match is not None and match.idname == QA_OP

    # Valid edits of a preferences key-map: none may be refused.
    item = ours(km)[0]
    item.type = 'F21'
    km.restore_item_to_default(item)
    stats["notes"]["item_restored"] = item.type == PREFS_TYPE
    count = len(ours(km))
    km.keymap_items.remove(ours(km)[0])
    check(len(ours(km)) == count - 1, "keymap_items.remove on a user key-map")
    wm.keyconfigs.update()
    km = user_keymap()
    stats["notes"]["removal_kept_by_preferences"] = len(ours(km)) == count - 1
    km.restore_to_default()
    km = user_keymap()
    stats["notes"]["keymap_restored"] = len(ours(km)) == count

    # A rebuild frees every item of the user key-maps. With the add-on items gone it allocates
    # fewer than it freed, so some of the references below point at an address no item has.
    before = [(k.name, k.space_type, k.region_type, kmi) for k in user.keymaps for kmi in k.keymap_items]
    for kmi in owned:
        addon_km.keymap_items.remove(kmi)
    wm.keyconfigs.update()
    live = item_addresses(wm)
    stale = [entry for entry in before if entry[3].as_pointer() not in live]
    check(stale, "the rebuild left no reference to a freed item")
    for km_name, km_space, km_region, kmi in stale[:PREFS_PROBES]:
        km = user.keymaps.find(km_name, space_type=km_space, region_type=km_region)
        if km is None:
            continue
        count = len(km.keymap_items)
        refused("preferences: keymap_items.remove", lambda: km.keymap_items.remove(kmi), ITEM_NOT_FOUND,
                banned=ITEM_NAMES)
        refused("preferences: restore_item_to_default", lambda: km.restore_item_to_default(kmi), ITEM_GONE)
        refused("preferences: to_string", lambda: kmi.to_string(), ITEM_GONE)
        check(len(km.keymap_items) == count, "a refused call changed a user key-map")
        stats["conclusive"]["preferences"] += 1
    check(stats["conclusive"]["preferences"] > 0, "no stale preferences item could be probed")
    if not existed:
        kc.keymaps.remove(addon_km)
    wm.keyconfigs.update()


def many_hotkeys(kc):
    """What an add-on with thousands of hotkeys does in register and unregister."""
    keymaps = [kc.keymaps.new(name=f"{PREFIX} bulk {index}", space_type='EMPTY') for index in range(BULK_KEYMAPS)]
    start = time.perf_counter()
    pairs = [(km, km.keymap_items.new(QA_OP, 'F13', 'PRESS')) for km in keymaps for _ in range(BULK_ITEMS)]
    added = time.perf_counter() - start
    start = time.perf_counter()
    for km, kmi in pairs:
        km.keymap_items.remove(kmi)
    removed = time.perf_counter() - start
    check(all(len(km.keymap_items) == 0 for km in keymaps), "not every hotkey was removed")
    drop(kc, keymaps)
    stats["hotkeys"] = {"count": len(pairs), "add_us": round(added / len(pairs) * 1e6, 2),
                        "remove_us": round(removed / len(pairs) * 1e6, 2)}
    check(added / len(pairs) < BUDGET_S and removed / len(pairs) < BUDGET_S,
          f"hotkeys are slow to add or remove: {stats['hotkeys']}")


def cleanup(wm, kc):
    for config in list(wm.keyconfigs):
        if config.name.startswith(PREFIX):
            wm.keyconfigs.remove(config)
    for km in [km for km in kc.keymaps if km.name.startswith(PREFIX)]:
        kc.keymaps.remove(km)


def main():
    wm = bpy.context.window_manager
    kc = wm.keyconfigs.addon
    check(kc is not None, "no add-on key configuration")
    try:
        valid_calls(wm, kc)
        stale_item(wm, kc)
        stale_keymap(wm, kc)
        stale_keyconfig(wm)
        preferences_keymaps(wm, kc)
        many_hotkeys(kc)
    finally:
        try:
            cleanup(wm, kc)
        except Exception as exc:  # noqa: BLE001 - never hide the check that failed
            print(f"stale_keymap_e2e: cleanup failed: {type(exc).__name__}", file=sys.stderr)
    print("stale_keymap_e2e: PASS", json.dumps(stats, sort_keys=True))


if __name__ == "__main__":
    main()
