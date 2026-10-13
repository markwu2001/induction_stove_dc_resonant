/* control.h - closed-loop control (main-loop context, runs once per completed sweep).
 *
 * Generic PI: e = sp - meas, u = u_i + kp*e, u_i += ki*e*dt, with output limits,
 * back-calculation anti-windup, rate limit and, for the freq and ps_ab actuators, a
 * ZVS guard that pushes the actuator up whenever the reference leg's lag behind its rising
 * edge (lag_ref, minus a deadtime bias) drops below zvs_lag_min (-90 = off; ps_ab only while
 * lag itself leaves room for it).
 * The actuator value is written into g_cfg.pwm and published to the modulator.
 */
#ifndef CONTROL_H
#define CONTROL_H

#include <stdbool.h>
#include "meas.h"
#include "cfg.h"

void control_step(const meas_t *m);
/* True while the controller owns the actuator parameter (it then rejects user writes) */
bool control_owns(const char *param_name);
float control_output(void);
/* Actuator limits after applying ctrl_min/ctrl_max (0 = the actuator's own bound, per side).
 * Returns false when the resulting range is empty. */
bool control_limits(const ctrl_cfg_t *c, float *lo, float *hi);
/* Re-initialise (bumpless) on the next step, e.g. after a config change */
void control_reset(void);

#endif
