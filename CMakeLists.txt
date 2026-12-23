# sts_lightspeed with all four characters, ascensions 0 to 20 and a reinforcement learning environment.
#   cmake -S . -B build -G "Visual Studio 17 2022" -A x64 -DSTS_PYTHON=ON -DPYTHON_EXECUTABLE=<python>
#   cmake --build build --config Release
cmake_minimum_required(VERSION 3.19)
project(sts_apollo_simulator VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
if(MSVC)
  add_compile_options(/O2 /bigobj /permissive- /Zc:__cplusplus /EHsc /W1)
  add_compile_definitions(_CRT_SECURE_NO_WARNINGS NOMINMAX)
else()
  add_compile_options(-O3 -Wno-shift-count-overflow)
endif()

file(GLOB_RECURSE CORE_SOURCES CONFIGURE_DEPENDS ${CMAKE_CURRENT_SOURCE_DIR}/src/*.cpp)
add_library(sts_core STATIC ${CORE_SOURCES})
target_include_directories(sts_core PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include ${CMAKE_CURRENT_SOURCE_DIR}/json/single_include)

# JSON-lines driver: plays a run and reports state, for tools that compare the simulator with the real game.
add_executable(sts_replay apps/replay.cpp)
target_link_libraries(sts_replay PRIVATE sts_core)

# RL-style throughput benchmark (agent steps/s with observation + action mask + resets).
add_executable(sts_bench apps/bench.cpp)
target_link_libraries(sts_bench PRIVATE sts_core)

# RL env checks (determinism, clone, slot reuse, thread parity, hidden-state leak) and env throughput.
add_executable(sts_env_check apps/env_check.cpp)
target_link_libraries(sts_env_check PRIVATE sts_core)

# Construct boundary states in tests, without adding state injection to the replay protocol.
add_executable(sts_capacity_check tests/native_capacity.cpp)
target_link_libraries(sts_capacity_check PRIVATE sts_core)

# Upstream's console app, tree search tests and Python module.
option(STS_UPSTREAM_APPS "build upstream main and test apps" OFF)
if(STS_UPSTREAM_APPS)
  foreach(app main test)
    add_executable(${app} apps/${app}.cpp)
    target_link_libraries(${app} PRIVATE sts_core)
  endforeach()
endif()

# Python module sts_env (bindings/sts_env.cpp): -DSTS_PYTHON=ON -DPYTHON_EXECUTABLE=<python>
option(STS_PYTHON "build the sts_env Python module" OFF)
if(STS_PYTHON)
  set_target_properties(sts_core PROPERTIES POSITION_INDEPENDENT_CODE ON)
  set(CMAKE_POLICY_VERSION_MINIMUM 3.5)
  add_subdirectory(pybind11)
  pybind11_add_module(sts_env bindings/sts_env.cpp)
  target_link_libraries(sts_env PRIVATE sts_core)
  if(MSVC)
    target_compile_options(sts_env PRIVATE /openmp)
  else()
    target_compile_options(sts_env PRIVATE -fopenmp)
    target_link_options(sts_env PRIVATE -fopenmp)
  endif()
endif()
