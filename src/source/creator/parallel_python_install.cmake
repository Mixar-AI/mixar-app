# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

# The experimental runtime has a distinct ABI and stdlib directory (python3.14t).
# Copy only that selected runtime, never the precompiled cp311 package tree.
if(NOT WITH_PYTHON OR WITH_PYTHON_MODULE OR NOT WITH_PYTHON_INSTALL)
  message(FATAL_ERROR "parallel-python currently requires an embedded, installed Python runtime")
endif()
if(NOT PYTHON_ABI_FLAGS STREQUAL "t")
  message(FATAL_ERROR "parallel-python ABI selection was lost during configuration")
endif()
install(
  DIRECTORY "${MIXAR_PYTHON_STDLIB}"
  DESTINATION "${TARGETDIR_VER}/python/lib"
  PATTERN "__pycache__" EXCLUDE
  PATTERN "*.pyc" EXCLUDE
  PATTERN "*.a" EXCLUDE
  PATTERN "test" EXCLUDE
  PATTERN "tests" EXCLUDE
)
install(PROGRAMS "${PYTHON_EXECUTABLE}" DESTINATION "${TARGETDIR_VER}/python/bin")
install(FILES "${PYTHON_LIBRARY}" DESTINATION "${TARGETDIR_VER}/python/lib")
get_filename_component(_include_name "${PYTHON_INCLUDE_DIR}" NAME)
install(DIRECTORY "${PYTHON_INCLUDE_DIR}/" DESTINATION "${TARGETDIR_VER}/python/include/${_include_name}")
unset(_include_name)

if(APPLE)
  set_property(TARGET mixar APPEND PROPERTY INSTALL_RPATH
    "@executable_path/../Resources/${BLENDER_VERSION}/python/lib"
    "${CMAKE_BINARY_DIR}/python-runtime"
  )
else()
  set_property(TARGET mixar APPEND PROPERTY BUILD_RPATH "${PYTHON_LIBPATH}")
  set_property(TARGET mixar APPEND PROPERTY INSTALL_RPATH "$ORIGIN/${BLENDER_VERSION}/python/lib")
endif()
