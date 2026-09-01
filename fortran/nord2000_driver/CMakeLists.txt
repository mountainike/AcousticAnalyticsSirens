cmake_minimum_required(VERSION 3.20)
project(nord2000_driver Fortran)

add_executable(nord2000_driver
    src/main.f90
)

# Vendor Nord2000 DLL import library (binary-only, not committed - see vendor/README.txt)
target_link_libraries(nord2000_driver PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}/vendor/Nord2000-DLL.lib"
)

set_target_properties(nord2000_driver PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/../../bin"
)

# The .lib only resolves symbols at build time - the .dll itself must sit
# next to the exe (or be on PATH) for the loader to find it at runtime.
add_custom_command(TARGET nord2000_driver POST_BUILD
    COMMAND ${CMAKE_COMMAND} -E copy_if_different
        "${CMAKE_CURRENT_SOURCE_DIR}/vendor/Nord2000-DLL.dll"
        "${CMAKE_CURRENT_SOURCE_DIR}/../../bin/Nord2000-DLL.dll"
)
