# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

# NVIDIA DLSS Ray Reconstruction, a Cycles viewport denoiser. Upstream defaults
# WITH_DLSS to OFF and turns it on only in its blender_release.cmake preset,
# which Mixar does not load. Runs before project(), from mixar_overrides.cmake.
#
# Cycles needs only these headers: the DLSS library comes with the user's
# NVIDIA driver. They are under NVIDIA's own licence, so they are fetched at
# configure time and never committed. Keep the version equal to DLSS_VERSION in
# upstream's build_files/buildbot/config/blender_version.cmake.
set(MIXAR_DLSS_VERSION 310.9.1)
set(MIXAR_DLSS_COMMIT 374959484e79a640feaba44c93ac8cfb0a03f5b5)
set(MIXAR_DLSS_HEADERS
  "nvsdk_ngx.h=dc38e7467cf415379c9d12ae1b6e4a494c453ed92720fb53e92aecb523e7b848"
  "nvsdk_ngx_defs.h=ea23f33497cd274860d1c25a97644fce807dcb0037c594547203343103fad03e"
  "nvsdk_ngx_defs_dlssd.h=2e97fe1595b1334f71b51724f2cb67496e8c296a7a2eec5606da53055882e716"
  "nvsdk_ngx_loader.h=abdf5f66a692620538357d29fdf78e3e2a677ee8140b7a638962ecb766585e75"
  "nvsdk_ngx_params.h=943bc8cc5cdae03b6303016fbad3183636f2335ae27a2d18776798c3b4efabbc"
  "nvsdk_ngx_standalone_common.h=38413c3338b0aea0202c07da95d426bfee7080a42913823fa2d9dd585b087b53"
  "nvsdk_ngx_standalone_cuda.h=b23436ed5040051ac8e81554c9af080f2463c941435bbc3b82222e5431a09499"
)

# Without a header Cycles only prints a status line and builds without DLSS, so
# a missing or altered one stops the configure instead.
function(mixar_fetch_dlss_headers directory)
  foreach(entry IN LISTS MIXAR_DLSS_HEADERS)
    string(REPLACE "=" ";" entry "${entry}")
    list(GET entry 0 name)
    list(GET entry 1 expected)
    set(header "${directory}/${name}")
    if(EXISTS "${header}")
      file(SHA256 "${header}" actual)
      if(actual STREQUAL expected)
        continue()
      endif()
    endif()
    set(url "https://raw.githubusercontent.com/NVIDIA/DLSS/${MIXAR_DLSS_COMMIT}/include/${name}")
    foreach(attempt RANGE 1 3)
      file(DOWNLOAD "${url}" "${header}.part" STATUS status TIMEOUT 30)
      list(GET status 0 code)
      if(code EQUAL 0)
        break()
      endif()
    endforeach()
    set(actual "")
    if(code EQUAL 0)
      file(SHA256 "${header}.part" actual)
    endif()
    if(NOT actual STREQUAL expected)
      file(REMOVE "${header}.part")
      message(FATAL_ERROR
        "Mixar: could not get the DLSS SDK header ${name} from ${url} "
        "(download: ${status}; sha256: '${actual}', expected ${expected}). "
        "Set MIXAR_DLSS=0 in .env to build without DLSS.")
    endif()
    file(RENAME "${header}.part" "${header}")
  endforeach()
endfunction()

# DLSS runs on the CUDA device; NVIDIA has no macOS driver.
mixar_env_bool(MIXAR_DLSS ON MIXAR_DLSS_ENABLED)
if(CMAKE_HOST_APPLE OR NOT MIXAR_CUDA_ENABLED)
  set(MIXAR_DLSS_ENABLED OFF)
endif()

if(MIXAR_DLSS_ENABLED)
  # Outside build/<env>, so a clean build does not download them again.
  get_filename_component(_mixar_dlss_dir
    "${CMAKE_CURRENT_LIST_DIR}/../build/_deps/dlss-${MIXAR_DLSS_VERSION}" ABSOLUTE)
  mixar_fetch_dlss_headers("${_mixar_dlss_dir}")
  set(DLSS_INCLUDE_DIR "${_mixar_dlss_dir}" CACHE PATH "DLSS SDK headers" FORCE)
endif()
set(WITH_DLSS ${MIXAR_DLSS_ENABLED} CACHE BOOL "Enable NVIDIA DLSS Ray Reconstruction support" FORCE)
message(STATUS "Mixar: DLSS ${MIXAR_DLSS_ENABLED}")
