/* meas.c - see meas.h */
#include "meas.h"
#include "analog.h"
#include <math.h>
#include <string.h>

#define PI_F 3.14159265f
#define RAD2DEG (180.0f / PI_F)

static float wrap180(float d)
{
    while (d > 180.0f) d -= 360.0f;
    while (d <= -180.0f) d += 360.0f;
    return d;
}

/* Fundamental (a*cos + b*sin) of a 0/1 square wave that is high on [th_r, th_r + len) */
static void square_fund(float th_r, float len, float *a, float *b)
{
    float th_f = th_r + len;
    *a = (sinf(th_f) - sinf(th_r)) / PI_F;
    *b = (cosf(th_r) - cosf(th_f)) / PI_F;
}

void meas_process(const sweep_t *s, const samp_cfg_t *sc, meas_t *o)
{
    memset(o, 0, sizeof *o);
    o->sweep_id = s->id;
    o->period = s->period;
    o->freq = (float)TIM_CLK_HZ / (float)s->period;

    float scc = 0, scs = 0, sss = 0, syc = 0, sys = 0, syy = 0, vsum = 0;
    float ipk = 0;
    int n = 0;
    for (int k = 0; k < s->n; k++) {
        vsum += analog_vbus_from_raw(s->raw[k][CH_VBUS]);
        for (int x = 0; x < NUM_LEGS; x++) {
            int c = sc->itank[x];
            if (!c || !(s->valid[k] & (1u << x))) continue;
            int ch = g_leg_ich[x];
            float th = sampler_pos_deg(s, k, ch) / RAD2DEG;
            float y = (float)c * analog_leg_current(x, s->raw[k][ch]);
            float cs = cosf(th), sn = sinf(th);
            scc += cs * cs; scs += cs * sn; sss += sn * sn;
            syc += y * cs; sys += y * sn; syy += y * y;
            if (fabsf(y) > ipk) ipk = fabsf(y);
            n++;
        }
    }
    o->vbus = vsum / (float)(s->n ? s->n : 1);
    o->fit_n = n;
    o->ipk = ipk;
    o->irms = n ? sqrtf(syy / (float)n) : NAN;

    /* Ideal tank-voltage fundamental from the switching pattern */
    float av = 0, bv = 0;
    const pwm_timing_t *tm = &s->tm;
    float T = (float)tm->period;
    for (int x = 0; x < NUM_LEGS; x++) {
        int c = sc->itank[x];
        if (!c || tm->mode[x] != LEG_PWM) continue;   /* LOW legs: no AC; OFF legs: unknown */
        float th_r = 2.0f * PI_F * ((float)tm->rise[x] - (float)tm->t_ref) / T;
        float len = 2.0f * PI_F * fmodf((float)tm->fall[x] - (float)tm->rise[x] + T, T) / T;
        float a, b;
        square_fund(th_r, len, &a, &b);
        av += (float)c * a;
        bv += (float)c * b;
    }
    av *= o->vbus;
    bv *= o->vbus;
    o->v1 = sqrtf(av * av + bv * bv);
    float a_v = atan2f(av, bv);
    o->v_ph = a_v * RAD2DEG;

    /* det ~ n^2 * (angular spread)^2 / 12: require roughly 30 deg or more of coverage, else
     * amplitude and phase cannot be separated reliably */
    float det = scc * sss - scs * scs;
    if (n < 6 || det < 0.02f * (float)n * (float)n) {
        o->valid = false;
        o->i1 = o->lag = o->icomm_r = o->icomm_f = o->lag_ref = o->fit_rms = o->z = o->power = o->i_ph = NAN;
        return;
    }
    float a = (syc * sss - sys * scs) / det;
    float b = (sys * scc - syc * scs) / det;
    float sse = syy - a * syc - b * sys;
    if (sse < 0) sse = 0;
    o->fit_rms = sqrtf(sse / (float)n);
    o->i1 = sqrtf(a * a + b * b);
    float a_i = atan2f(a, b);                  /* i = I1*sin(theta + a_i) */
    o->i_ph = a_i * RAD2DEG;
    /* no meaningful voltage reference (legs cancel, only LOW/OFF legs in itank, ps_ab ~ 0) */
    bool v_ok = o->v1 > 1e-3f * fmaxf(o->vbus, 1.0f);
    o->lag = v_ok ? wrap180((a_v - a_i) * RAD2DEG) : NAN;

    int r = sc->ref_leg;
    if (r < 0 || r >= NUM_LEGS) r = 0;
    float cr = sc->itank[r] ? (float)sc->itank[r] : 1.0f;
    float th_r = 2.0f * PI_F * ((float)tm->rise[r] - (float)tm->t_ref) / T;
    float th_f = 2.0f * PI_F * ((float)tm->fall[r] - (float)tm->t_ref) / T;
    if (tm->mode[r] == LEG_PWM) {
        o->icomm_r = cr * (a * cosf(th_r) + b * sinf(th_r));
        o->icomm_f = cr * (a * cosf(th_f) + b * sinf(th_f));
        /* reference leg current cr*i = I1*sin(theta + a_r): it lags the rising edge by
         * -(th_r + a_r), so icomm_r = -I1*sin(lag_ref) and 0 < lag_ref < 180 is ZVS. Equals lag
         * for a half bridge at 50 % duty and a full bridge at ps_ab = 180; lag - (180-ps_ab)/2
         * for leg A of a phase-shifted full bridge, lag - (180 - 360*duty_a)/2 for a duty-mode
         * half bridge on leg A */
        o->lag_ref = wrap180(-(th_r + atan2f(cr * a, cr * b)) * RAD2DEG);
    } else {
        o->icomm_r = o->icomm_f = o->lag_ref = NAN;   /* reference leg does not switch */
    }

    o->z = (v_ok && o->i1 > 1e-3f) ? o->v1 / o->i1 : NAN;
    o->power = v_ok ? 0.5f * o->v1 * o->i1 * cosf(o->lag / RAD2DEG) : NAN;
    o->valid = true;
}
