/* protect.h - hardware + software protection and fault latching.
 *
 * Hardware (independent of software timing, trips TIM1 break -> MOE = 0 in < 0.3 us):
 *   COMP1 (PA1, leg A shunt node) vs DAC3_CH1   -> over-current, current INTO the node
 *   COMP2 (PA7, leg B shunt node) vs DAC1_CH2   -> over-current
 *   COMP4 (PB0, leg C shunt node) vs DAC3_CH2   -> over-current
 *   COMP3 (PA0, VBUS divider)     vs DAC1_CH1   -> bus over-voltage
 *   HSE clock failure (CSS), core lockup -> TIM1 system break
 * The comparators see the *unamplified* biased shunt node (1.71 mV/A), so the trip level
 * is only accurate to roughly +/-5 A. They only see current while the corresponding
 * low-side FET (or its body diode) conducts.
 *
 * Software: per-sample current / VBUS limits (sampler ISR), and ~1 kHz checks of
 * VBUS UV/OV, NTC and MCU temperature, communication watchdog and the E-stop button.
 */
#ifndef PROTECT_H
#define PROTECT_H

#include <stdint.h>
#include <stdbool.h>
#include "cfg.h"

void protect_init(void);                       /* DACs + COMPs: call BEFORE pwm_init() */
void protect_apply(const prot_cfg_t *p, const cal_t *c);
void protect_trip_from_isr(uint32_t fault, uint32_t info);   /* any context */
static inline void protect_trip(uint32_t fault, uint32_t info) { protect_trip_from_isr(fault, info); }
void protect_poll(void);                       /* main loop, ~1 kHz */
void protect_comm_feed(void);                  /* every received line */
/* While a command executes (possibly printing for a long time) the comm watchdog pauses */
void protect_set_busy(bool busy);

uint32_t protect_latched(void);
uint32_t protect_active(void);                 /* conditions currently present */
uint32_t protect_clear(void);                  /* returns what is still latched */
/* New faults since the last call (for '!FAULT' events) */
uint32_t protect_take_new(void);
const char *protect_fault_name(int bit);
uint32_t protect_fault_count(int bit);
uint32_t protect_fault_info(int bit);
/* Check whether starting is allowed right now; returns 0 or an error code with *why */
int protect_check_start(const char **why);

/* Text note that survives a reset (HardFault / clock failure) and is reported at boot */
const char *protect_boot_note(void);

#endif
