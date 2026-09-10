#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

set -euo pipefail

# Load all settings from settings.sh
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/settings.sh"

echo "Clearing previous source directory..."
cd "$ROOT_DIR"
rm -rf "$SOURCE_DIR"
mkdir -p "$SOURCE_DIR"

echo "Copying upstream to source..."
# Exclude all git-related files and folders
OVERLAY_EXCLUDES=(--exclude='.git/')
if [[ "$MIXAR_BUILD_VARIANT" == "parallel-python" ]]; then
    # Precompiled non-Python libraries are read-only inputs. Avoid duplicating
    # tens of GB for an ABI experiment; Python selection is explicit in CMake.
    OVERLAY_EXCLUDES+=(--exclude='/lib/')
fi
rsync -a "${OVERLAY_EXCLUDES[@]}" \
    --exclude='.gitignore' \
    --exclude='.gitmodules' \
    --exclude='.gitattributes' \
    --exclude='.github/' \
    --exclude='.gitkeep' \
    --exclude='.vscode/' \
    --exclude='.idea/' \
    --exclude='.gitea/' \
    "$UPSTREAM_DIR/" "$SOURCE_DIR/"

if [[ "$MIXAR_BUILD_VARIANT" == "parallel-python" ]]; then
    ln -s "$UPSTREAM_DIR/lib" "$SOURCE_DIR/lib"
fi

# Check for upstream conflicts before overlaying
if [ -f "$ROOT_DIR/.overlay_manifest" ]; then
    echo "Checking for upstream overlay conflicts..."
    if ! "$SCRIPT_DIR/check_overlay_conflicts.sh" --check; then
        echo "WARNING: Upstream conflicts detected. Continuing build anyway."
        echo "Run 'scripts/unix/check_overlay_conflicts.sh --generate' after resolving."
    fi
fi

echo "Overlaying Mixar sources onto source..."
rsync -av "$SRC_DIR/" "$SOURCE_DIR/"

# Small upstream changes stay reviewable without copying multi-thousand-line
# Blender translation units into the overlay. Apply ONLY this reserved patch
# directory, in filename order, to the freshly assembled tree. Context drift
# fails the build; never fuzz-apply a concurrency change to an unknown location.
for mixar_patch in "$SRC_DIR/source/blender/mixar_patches/"*.patch; do
    [[ -f "$mixar_patch" ]] || continue
    patch -t -N -F 0 -p1 -d "$SOURCE_DIR" -i "$mixar_patch"
done

echo "Overlay complete."
