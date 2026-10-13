/* control.c - see control.h */
#include "control.h"
#include "cfg.h"
#include "pwm.h"
#include "sampler.h"
#include "sys.h"
#include <math.h>
#include <string.h>

static bool s_init;
static float s_ui, s_u;
static float s_floor;          /* ZVS-guard actuator floor (freq and ps_ab actuators) */
static uint32_t s_last_cyc;

void control_reset(void) { s_init = false; }

float control_output(void)
{
    return (s_init && g_cfg.ctrl.mode == CTRL_PI && pwm_state() == PWM_RUN) ? s_u : NAN;
}

static void act_native(int act, float *lo, float *hi)
{
    switch (act) {
    case CA_FREQ:   *lo = FREQ_MIN_HZ; *hi = FREQ_MAX_HZ; break;
    case CA_PS_AB:  *lo = 0.0f; *hi = 180.0f; break;
    /* duty_a: the leg fundamental ~ sin(pi*d) is monotonic only up to 0.5 */
    default:        *lo = 0.0f; *hi = 0.5f; break;
    }
}

bool control_limits(const ctrl_cfg_t *c, float *lo, float *hi)
{
    act_native(c->act, lo, hi);
    /* each side on its own: 0 = the actuator's own bound */
    if (c->out_min != 0.0f) *lo = fmaxf(*lo, c->out_min);
    if (c->out_max != 0.0f) *hi = fminf(*hi, c->out_max);
    return *lo <= *hi;
}

static float act_get(int act)
{
    switch (act) {
    case CA_FREQ:
        return g_cfg.pwm.freq;
    case CA_PS_AB: {
        /* from the phases actually configured (ps_ab is not updated by direct ph_a/ph_b) */
        float ps = 180.0f - (g_cfg.pwm.ph[0] - g_cfg.pwm.ph[1]);
        return fminf(fmaxf(ps, 0.0f), 180.0f);
    }
    default:
        return g_cfg.pwm.duty[0];
    }
}

static void act_set(int act, float u)
{
    switch (act) {
    case CA_FREQ:
        g_cfg.pwm.freq = u;
        pwm_apply_now(&g_cfg.pwm);          /* controller writes bypass freq_slew (ctrl_slew rules) */
        break;
    case CA_PS_AB:
        g_cfg.pwm.ps_ab = u;
        g_cfg.pwm.ph[0] = (180.0f - u) * 0.5f;
        g_cfg.pwm.ph[1] = -(180.0f - u) * 0.5f;
        pwm_apply(&g_cfg.pwm);
        break;
    default:
        g_cfg.pwm.duty[0] = u;
        pwm_apply(&g_cfg.pwm);
        break;
    }
    /* the sweep in progress was (partly) taken before this actuation */
    sampler_restart();
}

bool control_owns(const char *name)
{
    const ctrl_cfg_t *c = &g_cfg.ctrl;
    if (c->mode != CTRL_PI) return false;
    switch (c->act) {
    case CA_FREQ:  return strcmp(name, "freq") == 0;
    case CA_PS_AB: return strcmp(name, "ps_ab") == 0 || strcmp(name, "ph_a") == 0 || strcmp(name, "ph_b") == 0;
    default:       return strcmp(name, "duty_a") == 0;
    }
}

void control_step(const meas_t *m)
{
    const ctrl_cfg_t *c = &g_cfg.ctrl;
    if (c->mode != CTRL_PI || pwm_state() != PWM_RUN) {
        s_init = false;
        return;
    }
    pwm_status_t ps;
    pwm_get_status(&ps, false);
    if (ps.soft_starting) {                  /* let the soft start finish first */
        s_init = false;
        return;
    }
    float lo, hi;
    if (!control_limits(c, &lo, &hi)) {      /* rejected by params, but stay safe */
        s_init = false;
        return;
    }
    uint32_t now = DWT->CYCCNT;
    if (!s_init) {
        /* bumpless start from the present actuator value; if it lies outside [lo, hi] the
         * rate limit (if any) brings it in */
        s_u = s_ui = act_get(c->act);
        s_floor = lo;
        s_last_cyc = now;
        s_init = true;
        return;
    }
    if (ps.slewing) {                        /* previous output not fully applied yet: wait */
        s_last_cyc = now;                    /* (no integration over the wait) */
        return;
    }
    float dt = (float)(now - s_last_cyc) * (1.0f / (float)SYSCLK_HZ);
    s_last_cyc = now;
    if (dt > 0.5f) dt = 0.0f;                /* stale: no integration and no movement */
    if (!m->valid) return;
    if (g_cfg.samp.span_deg < 180.0f) return; /* zoomed sweeps do not characterise the period */

    float y;
    switch (c->meas) {
    case CM_I1:    y = m->i1; break;
    case CM_IRMS:  y = m->irms; break;
    case CM_LAG:   y = m->lag; break;
    case CM_ICOMM: y = m->icomm_r; break;
    default:       y = m->power; break;
    }
    if (isnan(y)) return;
    float e = c->sp - y;

    /* ZVS guard (freq and ps_ab actuators), judged on the reference leg's lag behind its own
     * rising edge (lag_ref; lag if the reference leg does not switch). On a phase-shifted
     * full bridge that is lag - (180-ps_ab)/2 for leg A, the leg that loses ZVS first, so a
     * higher ps_ab restores it. The lag is referenced to the ideal OCxREF edges; in hard
     * switching the real node edge comes up to a deadtime later, so judge on it minus that
     * worst-case bias. While it is too low, an actuator floor ratchets up (freq +1 %, ps_ab
     * +2 deg per step); it decays slowly once the lag is comfortably above the limit.
     * ps_ab can lift lag_ref at most up to lag (ps_ab = 180): while lag minus the bias is
     * below the limit (near or below resonance) more ps_ab only adds current, so the floor is
     * released to the PI instead. A released floor starts pushing again only with another
     * bias to spare, since lag itself drops by up to about the bias once leg A stops
     * hard-switching. zvs_lag_min = -90 (the bottom of its range) switches the guard off;
     * duty_a has no guard. */
    float lo_eff = lo;
    if ((c->act == CA_FREQ || c->act == CA_PS_AB) && c->zvs_lag_min > -90.0f) {
        float f = ps.f > 0.0f ? ps.f : g_cfg.pwm.freq;
        float bias = 180.0f * f * (ps.dt_hs_ns + ps.dt_ls_ns) * 1e-9f;
        float lag = isnan(m->lag_ref) ? m->lag : m->lag_ref;
        if (!isnan(lag)) {
            float lag_eff = lag - bias;
            bool fr = c->act == CA_FREQ;
            float room = fr ? INFINITY : m->lag - bias - c->zvs_lag_min; /* nan: no push/release */
            if (room < 0.0f)
                s_floor = lo;
            else if (lag_eff < c->zvs_lag_min && room >= (s_floor > lo ? 0.0f : bias))
                s_floor = fmaxf(s_floor, fminf(fr ? s_u * 1.01f : s_u + 2.0f, hi));
            else if (lag_eff > c->zvs_lag_min + 5.0f)
                s_floor = fmaxf(lo, fr ? s_floor * 0.998f : s_floor - 0.2f);
        }
        lo_eff = fminf(fmaxf(lo, s_floor), hi);
    } else {
        s_floor = lo;                        /* guard off: it restarts from the lower limit */
    }

    float ui = s_ui + c->ki * e * dt;
    float u_raw = ui + c->kp * e;
    float u = fminf(fmaxf(u_raw, lo_eff), hi);
    if (c->slew > 0.0f) {
        float step = c->slew * dt;           /* dt = 0 -> hold */
        u = fminf(fmaxf(u, s_u - step), s_u + step);
    }
    /* back-calculation anti-windup: whenever the output is limited (range, ZVS floor or
     * rate), the integrator follows the applied output instead of winding up */
    s_ui = (u == u_raw) ? ui : u - c->kp * e;
    if (u != s_u) act_set(c->act, u);
    s_u = u;
}
