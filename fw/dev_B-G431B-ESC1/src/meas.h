/* meas.h - derived measurements from an equivalent-time sweep (main-loop context).
 *
 * The tank current is i_tank = sum(itank_x * i_x). The board only has low-side shunts, so
 * each leg current is only observed while that leg's low side conducts; every valid
 * (leg, sample) pair is one observation at its own true sampling instant. A least-squares
 * fit of a*cos(theta) + b*sin(theta) over those observations gives the fundamental even
 * though only part of the period is visible (e.g. half of it for a half-bridge).
 *
 * The voltage side is not measured: the ideal tank-voltage fundamental is computed from
 * VBUS and the applied switching pattern (OCxREF edges, deadtime ignored).
 */
#ifndef MEAS_H
#define MEAS_H

#include <stdint.h>
#include <stdbool.h>
#include "sampler.h"

typedef struct {
    bool valid;
    uint32_t sweep_id;
    uint32_t period;
    float freq;
    float vbus;
    float i1;        /* A peak */
    float lag;       /* deg, + = current lags (inductive) */
    float irms;
    float ipk;
    float icomm_r, icomm_f;
    float lag_ref;   /* deg, ref leg current lag behind its OCxREF rising edge; 0..180 = ZVS turn-on */
    float fit_rms;
    int fit_n;
    float v1;        /* V peak */
    float z;
    float power;
    float i_ph;      /* deg, phase of the current fundamental (sin reference at t_ref) */
    float v_ph;
} meas_t;

void meas_process(const sweep_t *s, const samp_cfg_t *sc, meas_t *out);

#endif
