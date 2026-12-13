cmake_minimum_required(VERSION 3.18)
project(beat_bomberman_cpp LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release)
endif()

find_package(Python3 REQUIRED COMPONENTS Interpreter Development.Module)
find_package(pybind11 CONFIG REQUIRED)

pybind11_add_module(beat_bomberman_cpp MODULE
    src/FastSimulator.cpp
    src/SearchStrategies.cpp
    src/CppBotAgent.cpp
    src/bindings.cpp
)

target_include_directories(beat_bomberman_cpp PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/include
)

if(MSVC)
    target_compile_options(beat_bomberman_cpp PRIVATE /O2 /W4)
else()
    target_compile_options(beat_bomberman_cpp PRIVATE -O3 -Wall -Wextra -Wno-unused-parameter)
endif()

# Optionally install compiled extension directly into backend/ so `import beat_bomberman_cpp` works out of the box
if(DEFINED BEAT_BOMBERMAN_OUTPUT_DIR)
    set_target_properties(beat_bomberman_cpp PROPERTIES
        LIBRARY_OUTPUT_DIRECTORY "${BEAT_BOMBERMAN_OUTPUT_DIR}"
        RUNTIME_OUTPUT_DIRECTORY "${BEAT_BOMBERMAN_OUTPUT_DIR}"
    )
endif()
