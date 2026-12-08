cmake_minimum_required(VERSION 3.22)
project(DrawingStudioNative LANGUAGES C CXX)

find_package(Python REQUIRED COMPONENTS Interpreter Development.Module)
execute_process(
    COMMAND "${Python_EXECUTABLE}" -m pybind11 --cmakedir
    OUTPUT_VARIABLE pybind11_DIR OUTPUT_STRIP_TRAILING_WHITESPACE COMMAND_ERROR_IS_FATAL ANY
)
find_package(pybind11 CONFIG REQUIRED)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

include(FetchContent)
FetchContent_Declare(opennurbs
    GIT_REPOSITORY https://github.com/mcneel/opennurbs.git
    GIT_TAG v8.17.25066.07001
    GIT_SHALLOW TRUE
)
FetchContent_MakeAvailable(opennurbs)

pybind11_add_module(_brep_archive brep_archive.cpp)
target_compile_features(_brep_archive PRIVATE cxx_std_17)
target_link_libraries(_brep_archive PRIVATE opennurbsStatic)
install(TARGETS _brep_archive
    LIBRARY DESTINATION . COMPONENT DrawingStudio
    RUNTIME DESTINATION . COMPONENT DrawingStudio
)
install(FILES "${opennurbs_SOURCE_DIR}/LICENSE" DESTINATION licenses
    RENAME openNURBS.txt COMPONENT DrawingStudio)
