/* sampler.h - equivalent-time sampler.
 *
 * TIM8 is reset by every TIM1 update (start of a switching period) and counts the period
 * in 170 MHz ticks. Its CH4 (PWM mode 2, no preload) produces the ADC injected trigger
 * (TRGO2 = OC4REF rising) at an arbitrary position in the period. After each conversion the
 * ADC ISR programs the next position immediately; PWM mode 2 guarantees the next trigger
 * happens exactly at that position, later in the same period or in the next one. Successive
 * positions of a sweep therefore come from different periods (steady state assumed), giving
 * ~6 ns resolution independent of the ADC rate.
 *
 * TIM8 CH1 drives PA15 (J3 "PWM" pad) as a scope sync: rising edge at the phase reference
 * (0 deg) of every switching period while the bridge runs.
 *
 * When the bridge is idle TIM8 free-runs (65536 counts, 2.6 kHz trigger rate) so the
 * latest readings (currents, VBUS, ...) stay live.
 */
#ifndef SAMPLER_H
#define SAMPLER_H

#include <stdint.h>
#include <stdbool.h>
#include "cfg.h"
#include "analog.h"

typedef struct {
    uint16_t n;
    uint32_t id;
    uint32_t period;           /* counts */
    uint32_t t_ref;            /* counts */
    pwm_timing_t tm;           /* timing used for the whole sweep */
    uint16_t pos[SAMP_N_MAX];  /* rank-1 sampling instant, relative to t_ref, in 1/65536 period */
    uint16_t raw[SAMP_N_MAX][NCH];
    uint8_t valid[SAMP_N_MAX]; /* bit x: leg x current valid at its own sampling instant */
    uint32_t epoch;            /* configuration epoch (cli set counter) when the sweep started */
    float start, step;         /* window of this sweep: point k is nominally at (start + k*step) periods */
} sweep_t;

typedef struct {
    uint32_t seq;              /* increments with every conversion */
    uint16_t raw[NCH];
    uint16_t raw_valid_i[NUM_LEGS];  /* last valid current sample per leg */
    uint32_t valid_seq[NUM_LEGS];    /* seq of that sample (0 = never) */
} sampler_latest_t;

typedef struct {
    uint32_t conversions;
    uint32_t sweeps;
    uint32_t aborted;
    uint32_t gaps;
    uint32_t isr_max_cycles;
    uint32_t late;             /* conversion finished after the period boundary (diagnostic) */
    uint32_t stalls;           /* trigger re-armed by the stall guard */
    uint32_t p_imm, p_pre, p_rearm, p_reprog;  /* trigger scheduling paths (diagnostic) */
    uint32_t prot_samples;     /* protection-only samples (partial sweep window) */
} sampler_stats_t;

void sampler_init(void);
/* main loop; restart = abort the sweep in progress (anything but protection thresholds) */
void sampler_apply(const samp_cfg_t *c, const prot_cfg_t *p, bool restart);
void sampler_apply_cal(const cal_t *c);                          /* main loop */

/* Called by pwm.c (thread or TIM1 ISR context, see pwm.c) */
void sampler_on_start(const pwm_timing_t *t);
void sampler_on_period(const pwm_timing_t *t, bool timing_changed);
void sampler_on_stop(void);

/* New configuration epoch (every successful "set"): aborts the running sweep and restarts
 * the settle time; completed sweeps carry the epoch they were taken in. Main loop. */
void sampler_new_epoch(uint32_t epoch);

/* Abort the sweep in progress and restart the settle time without a new epoch (used after
 * the controller moved its actuator). Main loop. */
void sampler_restart(void);

/* Ask for a pause between triggers so a slow regular ADC conversion can complete. */
void sampler_request_gap(void);

/* Main loop: returns the newest completed sweep (or NULL). The buffer stays valid until the
 * next call of sampler_take_sweep(). */
const sweep_t *sampler_take_sweep(void);
void sampler_get_latest(sampler_latest_t *l);
void sampler_get_stats(sampler_stats_t *s, bool reset_max);

/* Position (deg, relative to t_ref) of each channel's sampling instant for sweep point k */
float sampler_pos_deg(const sweep_t *s, int k, int ch);

#endif
