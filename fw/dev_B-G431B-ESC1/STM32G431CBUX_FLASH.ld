/* Linker script for STM32G431CBU6 (B-G431B-ESC1)
 * FLASH  128 KB @ 0x08000000
 * SRAM    22 KB @ 0x20000000 (SRAM1 16K + SRAM2 6K)
 * CCMRAM  10 KB @ 0x10000000 (I-bus/D-bus, zero wait state). Holds the stack (bottom 4 KB)
 *                             and the time-critical ISR code (.ccmram, copied from flash at
 *                             reset, write-protected at boot).
 *         The same CCM memory is also aliased at 0x20005800; that alias is NOT part of
 *         the RAM region below, so nothing is placed twice.
 */
ENTRY(Reset_Handler)

/* Stack at the BOTTOM of CCM SRAM, growing down towards 0x0FFFxxxx (reserved): an overflow
 * faults (bus fault / lockup -> TIM1 system break) instead of corrupting the ISR code that
 * sits above it. The code starts on a 1 KB boundary so its pages can be write-protected. */
_estack = ORIGIN(CCMRAM) + 0x1000;
_Min_Heap_Size  = 0x0;
_Min_Stack_Size = 0x1000;  /* 4 KB: deepest print path + nested ISRs with FP context */

MEMORY
{
  FLASH (rx)  : ORIGIN = 0x08000000, LENGTH = 128K
  RAM    (xrw) : ORIGIN = 0x20000000, LENGTH = 22K
  CCMRAM (xrw) : ORIGIN = 0x10000000, LENGTH = 10K
}

SECTIONS
{
  .isr_vector :
  {
    . = ALIGN(4);
    KEEP(*(.isr_vector))
    . = ALIGN(4);
  } >FLASH

  .text :
  {
    . = ALIGN(4);
    *(.text)
    *(.text*)
    *(.glue_7)
    *(.glue_7t)
    *(.eh_frame)
    KEEP (*(.init))
    KEEP (*(.fini))
    . = ALIGN(4);
    _etext = .;
  } >FLASH

  .rodata :
  {
    . = ALIGN(4);
    *(.rodata)
    *(.rodata*)
    . = ALIGN(4);
  } >FLASH

  .ARM.extab : { *(.ARM.extab* .gnu.linkonce.armextab.*) } >FLASH
  .ARM : {
    __exidx_start = .;
    *(.ARM.exidx*)
    __exidx_end = .;
  } >FLASH

  .preinit_array :
  {
    PROVIDE_HIDDEN (__preinit_array_start = .);
    KEEP (*(.preinit_array*))
    PROVIDE_HIDDEN (__preinit_array_end = .);
  } >FLASH
  .init_array :
  {
    PROVIDE_HIDDEN (__init_array_start = .);
    KEEP (*(SORT(.init_array.*)))
    KEEP (*(.init_array*))
    PROVIDE_HIDDEN (__init_array_end = .);
  } >FLASH
  .fini_array :
  {
    PROVIDE_HIDDEN (__fini_array_start = .);
    KEEP (*(SORT(.fini_array.*)))
    KEEP (*(.fini_array*))
    PROVIDE_HIDDEN (__fini_array_end = .);
  } >FLASH

  _sidata = LOADADDR(.data);

  /* Initialized data; also holds RAM-resident functions placed in .ramfunc
   * (used for the time-critical ISRs to avoid flash wait states). */
  .data :
  {
    . = ALIGN(4);
    _sdata = .;
    *(.data)
    *(.data*)
    *(.ramfunc)
    *(.ramfunc*)
    . = ALIGN(4);
    _edata = .;
  } >RAM AT> FLASH

  . = ALIGN(4);
  .bss :
  {
    _sbss = .;
    __bss_start__ = _sbss;
    *(.bss)
    *(.bss*)
    *(COMMON)
    . = ALIGN(4);
    _ebss = .;
    __bss_end__ = _ebss;
  } >RAM

  /* Stack (bottom of CCM, see _estack) */
  ._stack (NOLOAD) :
  {
    _sstack = .;
    . = . + _Min_Stack_Size;
  } >CCMRAM

  /* Time-critical code, executed from CCM SRAM (copied from flash by the startup code) */
  _siccmram = LOADADDR(.ccmram);
  .ccmram :
  {
    . = ALIGN(1024);
    _sccmram = .;
    *(.ccmram)
    *(.ccmram*)
    . = ALIGN(4);
    _eccmram = .;
  } >CCMRAM AT> FLASH

  /* Not initialised at reset: used for a short fault note that survives a reset */
  .noinit (NOLOAD) :
  {
    . = ALIGN(4);
    *(.noinit)
    *(.noinit*)
    . = ALIGN(4);
  } >RAM

  ._user_heap :
  {
    . = ALIGN(8);
    PROVIDE ( end = . );
    PROVIDE ( _end = . );
    . = . + _Min_Heap_Size;
    . = ALIGN(8);
  } >RAM

  .ARM.attributes 0 : { *(.ARM.attributes) }
}
