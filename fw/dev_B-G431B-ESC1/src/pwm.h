/* pwm.h - TIM1 power-stage modulator for the three half-bridges.
 *
 * Two modulation modes:
 *  - MOD_PHASE: every switching leg is a 50 % square wave (TIM1 output-compare
 *    toggle mode, counter period = half the switching period, RCR = 1). Each leg
 *    has its own phase, so half-bridge, full-bridge and phase-shifted full bridge
 *    are all possible. Relative leg polarity is set by the initial OCxREF level
 *    (inv_x) and can only change while stopped.
 *  - MOD_DUTY: center-aligned PWM (CMS = 01, RCR = 1), per-leg duty, pulses
 *    centered at 90 deg (non-inverted) or 270 deg (inverted).
 *
 * Asymmetric deadtime: dt_hs (before high-side turn-on, DTG) and dt_ls (before
 * low-side turn-on, DTGF), both preloaded (DTPE) so they can be changed live.
 *
 * All register updates while running happen in the TIM1 update ISR at the start
 * of each period and take effect together at the next period (preload).
 */
#ifndef PWM_H
#define PWM_H

#include <stdint.h>
#include <stdbool.h>
#include "cfg.h"

typedef enum { PWM_IDLE = 0, PWM_PRECHARGE = 1, PWM_RUN = 2 } pwm_state_t;

typedef struct {
    pwm_state_t state;
    float f;                 /* applied frequency (quantized) */
    uint32_t period;         /* counts */
    float dt_hs_ns, dt_ls_ns;/* applied (quantized) */
    float ph[NUM_LEGS];      /* applied phases (deg) */
    float duty[NUM_LEGS];
    bool soft_starting;
    bool slewing;            /* applied values not yet at the setpoints (slew, soft start, pipeline) */
    uint32_t isr_max_cycles; /* worst-case update ISR duration since last read */
    uint32_t periods;        /* period counter since start */
    uint32_t overruns;       /* register writes that may have straddled a UEV (should stay 0) */
} pwm_status_t;

void pwm_init(void);
/* Publish a new configuration (main loop). Values must already be validated. */
void pwm_apply(const pwm_cfg_t *c);
/* Same, but the new frequency is applied without freq_slew (used by the controller) */
void pwm_apply_now(const pwm_cfg_t *c);
/* Start switching (main loop). Returns 0 or an error code (see protocol.md), with
 * a short reason in *why. */
int pwm_start(const char **why);
/* Stop immediately: MOE = 0, counter stopped, all gates low. Safe from any context. */
void pwm_stop(void);
/* Fastest possible kill (MOE = 0 only). Safe from any context, including faults. */
static inline void pwm_kill(void);

pwm_state_t pwm_state(void);
void pwm_get_status(pwm_status_t *s, bool reset_isr_max);
/* Encode/decode a deadtime in ns to the TIM1 DTG/DTGF 8-bit format (rounded, clamped). */
uint8_t pwm_dt_encode(float ns);
float pwm_dt_decode(uint8_t code);

/* ---- inline ---- */
#include "stm32g4xx.h"
static inline void pwm_kill(void) { TIM1->BDTR &= ~TIM_BDTR_MOE; }

#endif
