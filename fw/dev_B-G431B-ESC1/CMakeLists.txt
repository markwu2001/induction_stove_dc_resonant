cmake_minimum_required(VERSION 3.20)

if(NOT CMAKE_TOOLCHAIN_FILE)
  set(CMAKE_TOOLCHAIN_FILE "${CMAKE_CURRENT_SOURCE_DIR}/cmake/arm-none-eabi-gcc.cmake")
endif()
if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

project(esc_tank_fw C ASM)

set(MCU_FLAGS -mcpu=cortex-m4 -mthumb -mfpu=fpv4-sp-d16 -mfloat-abi=hard)

file(GLOB APP_SOURCES CONFIGURE_DEPENDS ${CMAKE_CURRENT_SOURCE_DIR}/src/*.c)

add_executable(${PROJECT_NAME}
  ${APP_SOURCES}
  vendor/cmsis_device_g4/Source/startup_stm32g431xx.s
  vendor/cmsis_device_g4/Source/system_stm32g4xx.c
  vendor/stm32g4_ll/Src/stm32g4xx_ll_utils.c
  vendor/stm32g4_ll/Src/stm32g4xx_ll_gpio.c
  vendor/stm32g4_ll/Src/stm32g4xx_ll_dma.c
)
set_target_properties(${PROJECT_NAME} PROPERTIES SUFFIX ".elf")

target_include_directories(${PROJECT_NAME} PRIVATE
  src
  vendor/cmsis_core/Include
  vendor/cmsis_device_g4/Include
  vendor/stm32g4_ll/Inc
)

target_compile_definitions(${PROJECT_NAME} PRIVATE
  STM32G431xx
  USE_FULL_LL_DRIVER
  HSE_VALUE=8000000U
  $<$<CONFIG:Debug>:DEBUG>
)

# Firmware version / git hash baked into the binary
execute_process(COMMAND git describe --always --dirty --abbrev=8
  WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR}
  OUTPUT_VARIABLE GIT_REV OUTPUT_STRIP_TRAILING_WHITESPACE ERROR_QUIET)
if(NOT GIT_REV)
  set(GIT_REV "nogit")
endif()
target_compile_definitions(${PROJECT_NAME} PRIVATE FW_GIT_REV="${GIT_REV}")

target_compile_options(${PROJECT_NAME} PRIVATE
  ${MCU_FLAGS}
  -std=gnu11
  -Wall -Wextra -Wno-unused-parameter -Wshadow -Wdouble-promotion -Wformat=2
  -fsingle-precision-constant
  -ffunction-sections -fdata-sections -fno-common
  $<$<CONFIG:Release>:-O2>
  $<$<CONFIG:Debug>:-Og -g3>
  $<$<CONFIG:Release>:-g>
  $<$<COMPILE_LANGUAGE:ASM>:-x assembler-with-cpp>
)

target_link_options(${PROJECT_NAME} PRIVATE
  ${MCU_FLAGS}
  -T${CMAKE_CURRENT_SOURCE_DIR}/STM32G431CBUX_FLASH.ld
  --specs=nano.specs
  -u _printf_float
  -Wl,--gc-sections
  -Wl,-Map=${PROJECT_NAME}.map,--cref
  -Wl,--print-memory-usage
  -Wl,--no-warn-rwx-segments
)
target_link_libraries(${PROJECT_NAME} PRIVATE m)

add_custom_command(TARGET ${PROJECT_NAME} POST_BUILD
  COMMAND ${CMAKE_OBJCOPY} -O ihex $<TARGET_FILE:${PROJECT_NAME}> ${PROJECT_NAME}.hex
  COMMAND ${CMAKE_OBJCOPY} -O binary $<TARGET_FILE:${PROJECT_NAME}> ${PROJECT_NAME}.bin
  COMMAND ${CMAKE_SIZE} $<TARGET_FILE:${PROJECT_NAME}>
  COMMENT "Generating .hex/.bin")
