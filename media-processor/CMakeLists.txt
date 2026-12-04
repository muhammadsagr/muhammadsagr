cmake_minimum_required(VERSION 3.16)
project(MediaProcessor VERSION 1.0.0 LANGUAGES C CXX)

set(CMAKE_C_STANDARD 99)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)
# Only the mp_* API is exported from the shared library.
set(CMAKE_C_VISIBILITY_PRESET hidden)
set(CMAKE_CXX_VISIBILITY_PRESET hidden)
set(CMAKE_VISIBILITY_INLINES_HIDDEN ON)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

option(MP_BUILD_TESTS "Build the native tests" ON)

if(MSVC)
  set(MP_WARNINGS /W4)
else()
  set(MP_WARNINGS -Wall -Wextra)
endif()

# ---- C: image type, filters, BMP/PPM codecs ---------------------------------
add_library(mpcore STATIC
  native/c/image.c
  native/c/filters.c
  native/c/image_io.c)
target_include_directories(mpcore PUBLIC native/c native/include)
target_compile_options(mpcore PRIVATE ${MP_WARNINGS})
if(NOT MSVC)
  target_link_libraries(mpcore PUBLIC m)
endif()

# ---- C++: pipeline, multithreaded video engine, ffmpeg integration ----------
find_package(Threads REQUIRED)
add_library(mpengine STATIC
  native/cpp/subprocess.cpp
  native/cpp/pipeline.cpp
  native/cpp/media.cpp)
target_include_directories(mpengine PUBLIC native/cpp)
target_link_libraries(mpengine PUBLIC mpcore Threads::Threads)
target_compile_options(mpengine PRIVATE ${MP_WARNINGS})

# ---- The shared library that C# loads ---------------------------------------
add_library(mediacore SHARED native/cpp/api.cpp)
target_link_libraries(mediacore PRIVATE mpengine)
target_compile_definitions(mediacore PRIVATE MEDIACORE_BUILDING MEDIACORE_VERSION="${PROJECT_VERSION}")
target_compile_options(mediacore PRIVATE ${MP_WARNINGS})
# Put the library straight in the build folder for every configuration
# (the $<0:> keeps multi-config generators from adding Debug/ or Release/).
set_target_properties(mediacore PROPERTIES
  LIBRARY_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/$<0:>"
  RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/$<0:>")
if(WIN32)
  set_target_properties(mediacore PROPERTIES PREFIX "")
endif()

# ---- Tests ------------------------------------------------------------------
if(MP_BUILD_TESTS)
  enable_testing()
  add_executable(test_filters native/tests/test_filters.c)
  target_link_libraries(test_filters PRIVATE mpcore)
  add_test(NAME c_filters COMMAND test_filters WORKING_DIRECTORY ${CMAKE_BINARY_DIR})

  add_executable(test_engine native/tests/test_engine.cpp)
  target_link_libraries(test_engine PRIVATE mpengine)
  add_test(NAME cpp_engine COMMAND test_engine WORKING_DIRECTORY ${CMAKE_BINARY_DIR})
endif()
