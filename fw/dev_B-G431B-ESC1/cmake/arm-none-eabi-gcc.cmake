# CMake toolchain file for arm-none-eabi-gcc (Cortex-M4F, STM32G431).
#
# The compiler is located in this order:
#   1. -DARM_GCC_DIR=<dir containing bin/arm-none-eabi-gcc>
#   2. environment variable ARM_GCC_DIR
#   3. PATH
set(CMAKE_SYSTEM_NAME Generic)
set(CMAKE_SYSTEM_PROCESSOR arm)
set(CMAKE_TRY_COMPILE_TARGET_TYPE STATIC_LIBRARY)

if(NOT ARM_GCC_DIR AND DEFINED ENV{ARM_GCC_DIR})
  set(ARM_GCC_DIR "$ENV{ARM_GCC_DIR}")
endif()
# Make the hint visible inside CMake's try_compile() sub-projects too
list(APPEND CMAKE_TRY_COMPILE_PLATFORM_VARIABLES ARM_GCC_DIR)

if(ARM_GCC_DIR)
  set(_hint "${ARM_GCC_DIR}/bin")
else()
  set(_hint "")
endif()

find_program(ARM_CC arm-none-eabi-gcc HINTS ${_hint} REQUIRED)
get_filename_component(_bin "${ARM_CC}" DIRECTORY)
if(CMAKE_HOST_WIN32)
  set(_exe ".exe")
else()
  set(_exe "")
endif()

set(CMAKE_C_COMPILER   "${_bin}/arm-none-eabi-gcc${_exe}")
set(CMAKE_ASM_COMPILER "${_bin}/arm-none-eabi-gcc${_exe}")
set(CMAKE_OBJCOPY      "${_bin}/arm-none-eabi-objcopy${_exe}" CACHE FILEPATH "objcopy")
set(CMAKE_SIZE         "${_bin}/arm-none-eabi-size${_exe}" CACHE FILEPATH "size")

set(CMAKE_FIND_ROOT_PATH_MODE_PROGRAM NEVER)
set(CMAKE_FIND_ROOT_PATH_MODE_LIBRARY ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_INCLUDE ONLY)
