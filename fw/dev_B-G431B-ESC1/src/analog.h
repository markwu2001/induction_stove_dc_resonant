/* analog.h - OPAMP shunt amplifiers, ADC1/ADC2 setup, slow channels, scaling.
 *
 * ADC clock: synchronous HCLK/4 = 42.5 MHz (one ADC cycle = 4 timer counts).
 * Dual mode "injected simultaneous" (ES0431 2.5.11 safe): one TIM8_TRGO2 trigger
 * starts both 4-rank injected sequences:
 *
 *   rank  ADC1                 ADC2                 SMP     sampling instant after rank 1
 *   1     IA  (VOPAMP1, ch13)  IB  (VOPAMP2, ch16)  12.5    0
 *   2     VBUS (PA0, ch1)      IC  (VOPAMP3, ch18)  12.5    25 cycles  (100 counts)
 *   3     VC  (PB11, ch14)     VA  (PA4, ch17)      24.5    62 cycles  (248 counts)
 *   4     NTC (PB14, ch5)      VB  (PC4, ch5)       24.5    99 cycles  (396 counts)
 *
 * Slow channels (VREFINT, MCU temperature, potentiometer) use ADC1 regular
 * conversions, one channel at a time, started from the main loop.
 */
#ifndef ANALOG_H
#define ANALOG_H

#include <stdint.h>
#include <stdbool.h>
#include "cfg.h"

enum { CH_IA = 0, CH_IB, CH_IC, CH_VA, CH_VB, CH_VC, CH_VBUS, CH_NTC, NCH };

/* Sampling instant of each channel relative to rank 1, in 170 MHz counts */
extern const uint16_t g_ch_offset_counts[NCH];
/* Channel holding the current of each leg */
static const uint8_t g_leg_ich[NUM_LEGS] = { CH_IA, CH_IB, CH_IC };
static const uint8_t g_leg_vch[NUM_LEGS] = { CH_VA, CH_VB, CH_VC };

/* Trigger -> rank-1 sampling instant, nominal (ns): TIM8 OC4 -> TRGO2 -> ADC latency
 * (2.125 cycles) + 12.5-cycle sampling window, plus the TIM1->TIM8 reset delay. */
#define ADC_LAT_NS_DEFAULT 360.0f

void analog_init(void);              /* OPAMPs + ADCs (calibrated, enabled, injected armed) */
void analog_poll(void);              /* main loop, ~1 kHz: slow channels + filtering */

/* Scaled values (main-loop context) */
float analog_vbus(void);             /* filtered */
float analog_t_ntc(void);
float analog_t_mcu(void);
float analog_vdda(void);
float analog_pot(void);

/* Raw -> engineering units with the current calibration */
static inline float raw_to_v(uint16_t raw) { return (float)raw * (ADC_VREF_V / ADC_FULL_SCALE); }
float analog_leg_current(int leg, uint16_t raw);   /* A, + = out of the switch node */
float analog_vbus_from_raw(uint16_t raw);
float analog_vph_from_raw(uint16_t raw);
float analog_ntc_from_raw(uint16_t raw);

/* Measure the current-sense zero offsets (bridge must be idle). Blocks ~100 ms.
 * Returns false if the readings are implausible (then the old values are kept). */
bool analog_calibrate_offsets(void);
/* True once a zero-offset calibration succeeded (boot or "cal"); start is refused otherwise */
bool analog_cal_valid(void);
/* Publish calibration (gains/zeros) to the analog/sampler code. Main loop. */
void analog_apply_cal(const cal_t *c);

/* OPAMP output voltage expected at 0 A from the nominal resistor network */
#define CS_ZERO_V_NOMINAL (CS_PGA_GAIN * CS_V_BIAS)

#endif
