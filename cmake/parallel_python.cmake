# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

# Loaded after mixar_overrides.cmake, only by the isolated parallel-python build.
# This selects an ABI; it DOES NOT assert that bpy is safe without the GIL.
if(CMAKE_VERSION VERSION_LESS 3.19)
  message(FATAL_ERROR "parallel-python needs CMake 3.19+ for runtime JSON validation")
endif()
if(NOT "$ENV{MIXAR_BUILD_VARIANT}" STREQUAL "parallel-python")
  message(FATAL_ERROR "Use scripts/unix/build.sh with MIXAR_BUILD_VARIANT=parallel-python")
endif()
if(CMAKE_HOST_WIN32)
  message(FATAL_ERROR "The free-threaded Windows dependency build is not implemented yet")
endif()

execute_process(
  COMMAND "$ENV{MIXAR_PARALLEL_PYTHON}" -I -c [=[
import json, sys, sysconfig
print(json.dumps({
    "version": "%d.%d" % sys.version_info[:2],
    "abiflags": sys.abiflags,
    "include": sysconfig.get_path("include"),
    "config_include": sysconfig.get_path("platinclude"),
    "prefix": sys.base_prefix,
    "stdlib": sysconfig.get_path("stdlib"),
    "purelib": sysconfig.get_path("purelib"),
    "libdir": sysconfig.get_config_var("LIBDIR"),
    "library": sysconfig.get_config_var("LDLIBRARY"),
    "executable": sys.executable,
    "free_threaded": sysconfig.get_config_var("Py_GIL_DISABLED") == 1,
    "gil_enabled": getattr(sys, "_is_gil_enabled", lambda: True)(),
}))
]=]
  RESULT_VARIABLE _probe_result
  OUTPUT_VARIABLE _runtime
  ERROR_VARIABLE _probe_error
  OUTPUT_STRIP_TRAILING_WHITESPACE
)
if(NOT _probe_result STREQUAL "0")
  message(FATAL_ERROR "Cannot probe parallel Python runtime: ${_probe_error}")
endif()
string(JSON _free_threaded GET "${_runtime}" free_threaded)
string(JSON _gil_enabled GET "${_runtime}" gil_enabled)
string(JSON _abi GET "${_runtime}" abiflags)
if(NOT _free_threaded OR _gil_enabled OR NOT _abi STREQUAL "t")
  message(FATAL_ERROR "parallel-python requires a non-debug free-threaded runtime with its GIL disabled")
endif()

function(_mixar_python_cache variable field type)
  string(JSON _value GET "${_runtime}" "${field}")
  if(_value MATCHES "[;\n\r]")
    message(FATAL_ERROR "Unsupported delimiter in Python runtime ${field}")
  endif()
  set(${variable} "${_value}" CACHE ${type} "Isolated parallel Python ${field}" FORCE)
endfunction()

_mixar_python_cache(PYTHON_VERSION version STRING)
_mixar_python_cache(PYTHON_ABI_FLAGS abiflags STRING)
_mixar_python_cache(PYTHON_ROOT_DIR prefix PATH)
_mixar_python_cache(PYTHON_INCLUDE_DIR include PATH)
_mixar_python_cache(PYTHON_INCLUDE_CONFIG_DIR config_include PATH)
_mixar_python_cache(PYTHON_LIBPATH libdir PATH)
_mixar_python_cache(PYTHON_SITE_PACKAGES purelib PATH)
_mixar_python_cache(PYTHON_EXECUTABLE executable FILEPATH)
_mixar_python_cache(MIXAR_PYTHON_STDLIB stdlib PATH)
string(JSON _library GET "${_runtime}" library)
if(_library MATCHES "[/\\\\;\n\r]")
  message(FATAL_ERROR "Python library must be a basename")
endif()
set(PYTHON_LIBRARY "${PYTHON_LIBPATH}/${_library}" CACHE FILEPATH "Parallel Python library" FORCE)
if(NOT EXISTS "${PYTHON_LIBRARY}" OR NOT EXISTS "${PYTHON_INCLUDE_DIR}/Python.h" OR
   NOT EXISTS "${MIXAR_PYTHON_STDLIB}/encodings/__init__.py")
  message(FATAL_ERROR "Parallel Python runtime lacks its shared library, headers or standard library")
endif()
if(CMAKE_HOST_APPLE)
  # Use our own dylib copy with a relocatable install name. Never modify the
  # developer-supplied runtime; its executable continues using its own library.
  file(MAKE_DIRECTORY "${CMAKE_BINARY_DIR}/python-runtime")
  configure_file("${PYTHON_LIBRARY}" "${CMAKE_BINARY_DIR}/python-runtime/${_library}" COPYONLY)
  execute_process(
    COMMAND install_name_tool -id "@rpath/${_library}" "${CMAKE_BINARY_DIR}/python-runtime/${_library}"
    RESULT_VARIABLE _install_name_result
  )
  if(NOT _install_name_result STREQUAL "0")
    message(FATAL_ERROR "Cannot prepare the isolated Python dylib install name")
  endif()
  set(PYTHON_LIBRARY "${CMAKE_BINARY_DIR}/python-runtime/${_library}" CACHE FILEPATH "Parallel Python library" FORCE)
endif()
set(MIXAR_PARALLEL_PYTHON_ABI ON CACHE BOOL "Experimental ABI migration, not bpy concurrency" FORCE)

execute_process(
  COMMAND "$ENV{MIXAR_PARALLEL_PYTHON}" -I -c
    "import sys; sys.path.insert(0, sys.argv[1]); import numpy; assert numpy.__version__ == '2.5.3'; print(numpy.get_include())"
    "${CMAKE_BINARY_DIR}/python-build-deps"
  RESULT_VARIABLE _numpy_result
  OUTPUT_VARIABLE _numpy_include
  ERROR_VARIABLE _numpy_error
  OUTPUT_STRIP_TRAILING_WHITESPACE
)
if(NOT _numpy_result STREQUAL "0" OR NOT EXISTS "${_numpy_include}/numpy/arrayobject.h")
  message(FATAL_ERROR "Cannot resolve the isolated NumPy headers: ${_numpy_error}")
endif()
set(PYTHON_NUMPY_PATH "${CMAKE_BINARY_DIR}/python-build-deps" CACHE PATH "Isolated NumPy package root" FORCE)
set(PYTHON_NUMPY_INCLUDE_DIRS "${_numpy_include}" CACHE PATH "Matching NumPy headers" FORCE)

# Native binding bring-up profile. Each omitted dependency must be rebuilt and
# restored before the full parallel bpy goal can pass its feature-coverage gate.
set(WITH_USD OFF CACHE BOOL "USD's bundled Python ABI must migrate separately" FORCE)
set(WITH_HYDRA OFF CACHE BOOL "Requires the migrated USD bindings" FORCE)
set(WITH_AUDASPACE ON CACHE BOOL "Rebuild audio bindings against the selected Python ABI" FORCE)
set(WITH_SYSTEM_AUDASPACE OFF CACHE BOOL "Do not link bindings built for another Python ABI" FORCE)
set(WITH_MOD_FLUID ON CACHE BOOL "Rebuild Mantaflow bindings against the selected Python ABI" FORCE)
set(WITH_PYTHON_NUMPY ON CACHE BOOL "Use the isolated NumPy headers" FORCE)
if(CMAKE_HOST_APPLE)
  set(WITH_COREAUDIO ON CACHE BOOL "Restore audio after the initial binding bring-up" FORCE)
endif()
set(WITH_PYTHON_INSTALL_NUMPY OFF CACHE BOOL "Do not copy cp311 NumPy into the new runtime" FORCE)
set(WITH_PYTHON_INSTALL_ZSTANDARD OFF CACHE BOOL "Do not copy cp311 extension packages" FORCE)
set(WITH_PYTHON_SAFETY ON CACHE BOOL "Keep RNA lifetime diagnostics during migration" FORCE)

message(STATUS "Experimental Python ABI: ${PYTHON_VERSION}${PYTHON_ABI_FLAGS}")
message(STATUS "Python library: ${PYTHON_LIBRARY}")
unset(_probe_result)
unset(_probe_error)
unset(_runtime)
unset(_free_threaded)
unset(_gil_enabled)
unset(_abi)
unset(_library)
