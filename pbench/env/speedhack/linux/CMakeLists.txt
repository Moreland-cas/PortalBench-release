cmake_minimum_required(VERSION 3.16)
project(xspeedhack_linux LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

find_package(Threads REQUIRED)

add_library(xspeedhack_build_flags INTERFACE)
target_compile_options(
    xspeedhack_build_flags
    INTERFACE
        -m32
        -Wall
        -Wextra
        -Wpedantic
)
target_link_options(xspeedhack_build_flags INTERFACE -m32)

add_library(xspeedhack_preload SHARED src/xspeedhack_preload.cpp)
set_target_properties(xspeedhack_preload PROPERTIES OUTPUT_NAME xspeedhack32)
target_link_libraries(
    xspeedhack_preload
    PRIVATE
        xspeedhack_build_flags
        Threads::Threads
        dl
)
