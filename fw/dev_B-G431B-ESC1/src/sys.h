/* sys.h - clocks, time base, watchdog, misc system services */
#ifndef SYS_H
#define SYS_H

#include <stdint.h>
#include <stdbool.h>
#include "stm32g4xx.h"

/* Configure SYSCLK = 170 MHz (range 1 boost) from the 8 MHz HSE crystal,
 * falling back to HSI16 if the HSE does not start. Enables SysTick (1 kHz)
 * and the DWT cycle counter. Returns true if HSE is in use. */
bool sys_clock_init(void);
bool sys_using_hse(void);

/* Milliseconds since boot (SysTick). */
uint32_t sys_millis(void);
/* Free-running CPU cycle counter (DWT->CYCCNT, 170 MHz). */
static inline uint32_t sys_cycles(void) { return DWT->CYCCNT; }
void sys_delay_us(uint32_t us);
void sys_delay_ms(uint32_t ms);

/* Independent watchdog, ~timeout_ms (LSI 32 kHz). Call sys_wdg_kick() from the main loop. */
void sys_wdg_init(uint32_t timeout_ms);
static inline void sys_wdg_kick(void) { IWDG->KR = 0xAAAAu; }

/* RCC_CSR reset flags captured at boot (before they are cleared). */
uint32_t sys_reset_flags(void);
const char *sys_reset_cause_str(void);

/* Bytes of stack never used since reset (the stack is painted by the startup code) */
uint32_t sys_stack_free(void);

/* 96-bit unique device ID */
void sys_uid(uint32_t out[3]);

/* Place a function in CCM SRAM (zero wait state, I-bus). Used for the per-period ISRs:
 * running them from flash with a cold ART cache costs ~2-3x and made worst cases >10 us. */
#define RAMFUNC __attribute__((section(".ccmram"), noinline))

/* Rounding helpers usable inside RAMFUNCs (no calls into flash libm) */
static inline int32_t iroundf(float x) { return (int32_t)(x >= 0.0f ? x + 0.5f : x - 0.5f); }
static inline float ffloorf(float x) { int32_t i = (int32_t)x; return (float)(i - (x < (float)i)); }

/* Critical sections that nest (save/restore PRIMASK). */
static inline uint32_t irq_save(void) { uint32_t p = __get_PRIMASK(); __disable_irq(); return p; }
static inline void irq_restore(uint32_t p) { __set_PRIMASK(p); }

#endif
