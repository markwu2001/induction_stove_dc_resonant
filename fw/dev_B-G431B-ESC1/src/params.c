/* params.c - parameter table, defaults, validation and publishing */
#include "params.h"
#include "cfg.h"
#include "pwm.h"
#include "protect.h"
#include "analog.h"
#include "sampler.h"
#include "control.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <math.h>

cfg_t g_cfg;

void cfg_defaults(cfg_t *c)
{
    memset(c, 0, sizeof *c);
    pwm_cfg_t *p = &c->pwm;
    p->mode = MOD_PHASE;
    p->freq = 40000.0f;
    p->freq_slew = 0.0f;
    p->fstart = 0.0f;
    p->start_slew = 100.0f;
    p->dt_hs = 500.0f;
    p->dt_ls = 500.0f;
    p->leg[0] = LEG_PWM;
    p->leg[1] = LEG_OFF;
    p->leg[2] = LEG_OFF;
    p->ps_ab = 180.0f;
    p->ph_slew = 0.0f;
    for (int x = 0; x < NUM_LEGS; x++) p->duty[x] = 0.5f;
    p->precharge_us = 100.0f;
    /* STL180N6F7 through 33 R gate resistors: ~250-300 ns turn-off + ~105 ns L6387 delay.
     * Deadtimes below this risk shoot-through; lower dt_min deliberately to explore. */
    p->dt_min = 250.0f;

    c->prot.ocp_hw = 30.0f;
    c->prot.ovp_hw = 30.0f;
    c->prot.ocp_sw = 25.0f;
    c->prot.vbus_min = 9.0f;
    c->prot.vbus_max = 28.0f;
    c->prot.temp_max = 80.0f;
    c->prot.wdt_ms = 0;

    c->samp.n = 64;
    c->samp.start_deg = 0.0f;
    c->samp.span_deg = 360.0f;
    c->samp.settle = 60;      /* > 3 tank time constants (Q/(pi f0)) for Q up to ~50 */
    c->samp.i_blank_ns = 800.0f;
    c->samp.itank[0] = 1;
    c->samp.ref_leg = 0;
    c->samp.adc_lat_ns = ADC_LAT_NS_DEFAULT;

    c->ctrl.mode = CTRL_OFF;
    c->ctrl.meas = CM_I1;
    c->ctrl.act = CA_FREQ;
    c->ctrl.zvs_lag_min = 10.0f;

    for (int x = 0; x < NUM_LEGS; x++) {
        c->cal.i_gain[x] = 1.0f / CS_V_PER_A;
        c->cal.i_zero[x] = CS_ZERO_V_NOMINAL;
    }
    c->cal.vbus_gain = 1.0f / VBUS_DIV;
    c->cal.vph_gain = 1.0f / VPH_DIV;
    c->cal.vph_off = VPH_DIODE_V * (1.0f - VPH_DIV);
    c->cal.ntc_beta = NTC_BETA_DEFAULT;
}

/* ---------------- table ---------------- */
static const char *const E_MODE[] = { "phase", "duty", NULL };
static const char *const E_LEG[] = { "off", "pwm", "low", NULL };
static const char *const E_CTRL[] = { "off", "pi", NULL };
static const char *const E_CMEAS[] = { "i1", "irms", "lag", "icomm", "power", NULL };
static const char *const E_CACT[] = { "freq", "ps_ab", "duty_a", NULL };

#define OFS(f) ((uint16_t)offsetof(cfg_t, f))
#define F(n, fl, g, f, lo, hi, u, d)  { n, PT_F, fl, g, OFS(f), lo, hi, u, NULL, d }
#define I(n, fl, g, f, lo, hi, u, d)  { n, PT_I, fl, g, OFS(f), lo, hi, u, NULL, d }
#define B(n, fl, g, f, d)             { n, PT_B, fl, g, OFS(f), 0, 1, "", NULL, d }
#define E(n, fl, g, f, en, d)         { n, PT_E, fl, g, OFS(f), 0, 0, "", en, d }
#define LV PF_LIVE

const param_t g_params[] = {
    /* modulator */
    E("mode", 0, G_PWM, pwm.mode, E_MODE, "phase: 50% legs with per-leg phase; duty: center-aligned PWM with per-leg duty"),
    F("freq", LV, G_PWM, pwm.freq, FREQ_MIN_HZ, FREQ_MAX_HZ, "Hz", "switching frequency setpoint"),
    F("freq_slew", LV, G_PWM, pwm.freq_slew, 0, 1e6f, "Hz/ms", "max rate of change of the applied frequency (0 = instant)"),
    F("fstart", LV, G_PWM, pwm.fstart, 0, FREQ_MAX_HZ, "Hz", "soft start frequency, ramps to freq at start_slew (0 = off)"),
    F("start_slew", LV, G_PWM, pwm.start_slew, 0.1f, 1e6f, "Hz/ms", "soft start ramp rate"),
    F("dt_hs", LV, G_PWM, pwm.dt_hs, 0, DT_MAX_NS, "ns", "deadtime before each high-side turn-on (DTG)"),
    F("dt_ls", LV, G_PWM, pwm.dt_ls, 0, DT_MAX_NS, "ns", "deadtime before each low-side turn-on (DTGF)"),
    F("dt_min", LV, G_PWM, pwm.dt_min, 0, 2000.0f, "ns", "floor for dt_hs/dt_ls (shoot-through guard); lower deliberately"),
    E("leg_a", LV, G_PWM, pwm.leg[0], E_LEG, "leg A (OUT1): off / pwm / low (low side held on); off<->pwm live"),
    E("leg_b", LV, G_PWM, pwm.leg[1], E_LEG, "leg B (OUT2)"),
    E("leg_c", LV, G_PWM, pwm.leg[2], E_LEG, "leg C (OUT3)"),
    B("inv_a", 0, G_PWM, pwm.inv[0], "invert leg A (+180 deg)"),
    B("inv_b", 0, G_PWM, pwm.inv[1], "invert leg B (+180 deg)"),
    B("inv_c", 0, G_PWM, pwm.inv[2], "invert leg C (+180 deg)"),
    F("ph_a", LV, G_PWM, pwm.ph[0], -PH_LIMIT_DEG, PH_LIMIT_DEG, "deg", "leg A phase (phase mode)"),
    F("ph_b", LV, G_PWM, pwm.ph[1], -PH_LIMIT_DEG, PH_LIMIT_DEG, "deg", "leg B phase (phase mode)"),
    F("ph_c", LV, G_PWM, pwm.ph[2], -PH_LIMIT_DEG, PH_LIMIT_DEG, "deg", "leg C phase (phase mode)"),
    F("ps_ab", LV, G_PWM, pwm.ps_ab, 0, 180.0f, "deg", "A-B phase shift (needs inv_b=1): sets ph_a=(180-ps)/2, ph_b=-(180-ps)/2"),
    F("ph_slew", LV, G_PWM, pwm.ph_slew, 0, 1e6f, "deg/ms", "max rate of change of applied phases (0 = instant)"),
    F("duty_a", LV, G_PWM, pwm.duty[0], 0, DUTY_MAX, "", "leg A duty (duty mode)"),
    F("duty_b", LV, G_PWM, pwm.duty[1], 0, DUTY_MAX, "", "leg B duty (duty mode)"),
    F("duty_c", LV, G_PWM, pwm.duty[2], 0, DUTY_MAX, "", "leg C duty (duty mode)"),
    F("precharge_us", LV, G_PWM, pwm.precharge_us, 10.0f, 10000.0f, "us", "low sides on for this long before switching starts"),
    /* protection */
    F("ocp_hw", LV, G_PROT, prot.ocp_hw, 5.0f, 40.0f, "A", "hardware over-current trip (into the node via low side), +/-5 A"),
    F("ovp_hw", LV, G_PROT, prot.ovp_hw, 10.0f, 34.0f, "V", "hardware VBUS over-voltage trip"),
    F("ocp_sw", LV, G_PROT, prot.ocp_sw, 1.0f, 70.0f, "A", "software trip on any valid current sample"),
    F("vbus_min", LV, G_PROT, prot.vbus_min, 0, 30.0f, "V", "start refused / fault 'uv' below this"),
    F("vbus_max", LV, G_PROT, prot.vbus_max, 5.0f, 34.0f, "V", "fault 'ov_sw' above this"),
    F("temp_max", LV, G_PROT, prot.temp_max, 20.0f, 120.0f, "degC", "power stage NTC limit"),
    I("wdt_ms", LV, G_PROT, prot.wdt_ms, 0, 60000, "ms", "comm watchdog while running (0 = off)"),
    /* sampler */
    I("samp_n", LV, G_SAMP, samp.n, 8, SAMP_N_MAX, "", "points per equivalent-time sweep"),
    F("samp_start", LV, G_SAMP, samp.start_deg, -360.0f, 360.0f, "deg", "sweep window start"),
    F("samp_span", LV, G_SAMP, samp.span_deg, 1.0f, 360.0f, "deg", "sweep window span"),
    I("samp_settle", LV, G_SAMP, samp.settle, 0, 100000, "periods", "wait after any change before sweeping"),
    F("i_blank_ns", LV, G_SAMP, samp.i_blank_ns, 0, 5000.0f, "ns", "current samples this close after low-side turn-on are invalid"),
    I("itank_a", LV, G_SAMP, samp.itank[0], -1, 1, "", "tank current = sum(itank_x * i_x)"),
    I("itank_b", LV, G_SAMP, samp.itank[1], -1, 1, "", "tank current coefficient of leg B"),
    I("itank_c", LV, G_SAMP, samp.itank[2], -1, 1, "", "tank current coefficient of leg C"),
    I("ref_leg", LV, G_SAMP, samp.ref_leg, 0, 2, "", "leg whose edges define icomm_r/icomm_f"),
    F("adc_lat_ns", LV, G_SAMP, samp.adc_lat_ns, -1000.0f, 2000.0f, "ns", "trigger to first-rank sampling instant"),
    /* control */
    E("ctrl", LV, G_CTRL, ctrl.mode, E_CTRL, "closed loop: off / pi"),
    E("ctrl_meas", LV, G_CTRL, ctrl.meas, E_CMEAS, "controlled quantity"),
    E("ctrl_act", LV, G_CTRL, ctrl.act, E_CACT, "actuator"),
    F("ctrl_sp", LV, G_CTRL, ctrl.sp, -1e6f, 1e6f, "", "setpoint (unit of ctrl_meas)"),
    F("ctrl_kp", LV, G_CTRL, ctrl.kp, -1e9f, 1e9f, "", "u = u_i + kp*(sp - meas)"),
    F("ctrl_ki", LV, G_CTRL, ctrl.ki, -1e9f, 1e9f, "1/s", "u_i += ki*(sp - meas)*dt"),
    F("ctrl_min", LV, G_CTRL, ctrl.out_min, -1e6f, 1e6f, "", "actuator lower limit (min=max=0: actuator range)"),
    F("ctrl_max", LV, G_CTRL, ctrl.out_max, -1e6f, 1e6f, "", "actuator upper limit"),
    F("ctrl_slew", LV, G_CTRL, ctrl.slew, 0, 1e9f, "1/s", "actuator rate limit, units per second (0 = none)"),
    F("zvs_lag_min", LV, G_CTRL, ctrl.zvs_lag_min, -90.0f, 90.0f, "deg", "freq/ps_ab: push actuator up while lag_ref minus deadtime bias is below this (-90 = off)"),
    /* calibration */
    F("ia_gain", LV, G_CAL, cal.i_gain[0], 1.0f, 1000.0f, "A/V", "leg A current per volt at the OPAMP output"),
    F("ib_gain", LV, G_CAL, cal.i_gain[1], 1.0f, 1000.0f, "A/V", "leg B current per volt"),
    F("ic_gain", LV, G_CAL, cal.i_gain[2], 1.0f, 1000.0f, "A/V", "leg C current per volt"),
    F("ia0", PF_RO, G_CAL, cal.i_zero[0], 0, 3.3f, "V", "leg A zero-current OPAMP output (cal)"),
    F("ib0", PF_RO, G_CAL, cal.i_zero[1], 0, 3.3f, "V", "leg B zero-current OPAMP output (cal)"),
    F("ic0", PF_RO, G_CAL, cal.i_zero[2], 0, 3.3f, "V", "leg C zero-current OPAMP output (cal)"),
    F("vbus_gain", LV, G_CAL, cal.vbus_gain, 1.0f, 100.0f, "V/V", "VBUS per volt at PA0"),
    F("vph_gain", LV, G_CAL, cal.vph_gain, 1.0f, 100.0f, "V/V", "switch node volts per volt at BEMF pin"),
    F("vph_off", LV, G_CAL, cal.vph_off, -1.0f, 1.0f, "V", "BEMF pin volts at 0 V switch node"),
    F("ntc_beta", LV, G_CAL, cal.ntc_beta, 1000.0f, 10000.0f, "K", "NTC beta"),
};
const size_t g_nparams = sizeof g_params / sizeof g_params[0];

const param_t *param_find(const char *name)
{
    for (size_t i = 0; i < g_nparams; i++)
        if (strcmp(g_params[i].name, name) == 0) return &g_params[i];
    return NULL;
}

static void *pptr(const param_t *p, const void *cfg) { return (uint8_t *)cfg + p->offset; }

char *param_format(const param_t *p, const void *cfg, char *buf, size_t len)
{
    void *v = pptr(p, cfg);
    switch (p->type) {
    case PT_F: snprintf(buf, len, "%.6g", (double)*(float *)v); break;
    case PT_I: snprintf(buf, len, "%ld", (long)*(int32_t *)v); break;
    case PT_B: snprintf(buf, len, "%d", *(int32_t *)v ? 1 : 0); break;
    default: {
        int32_t e = *(int32_t *)v;
        int n = 0;
        while (p->enums[n]) n++;
        snprintf(buf, len, "%s", (e >= 0 && e < n) ? p->enums[e] : "?");
        break;
    }
    }
    return buf;
}

int param_parse(const param_t *p, void *cfg, const char *t, const char **why)
{
    void *v = pptr(p, cfg);
    char *end;
    switch (p->type) {
    case PT_F: {
        float f = strtof(t, &end);
        if (end == t || *end || !isfinite(f)) { *why = "not a number"; return 2; }
        if (f < p->min || f > p->max) { *why = "out of range"; return 4; }
        *(float *)v = f;
        return 0;
    }
    case PT_I: {
        long i = strtol(t, &end, 0);
        if (end == t || *end) { *why = "not an integer"; return 2; }
        if ((float)i < p->min || (float)i > p->max) { *why = "out of range"; return 4; }
        *(int32_t *)v = (int32_t)i;
        return 0;
    }
    case PT_B:
        if (!strcmp(t, "1") || !strcasecmp(t, "true") || !strcasecmp(t, "on")) { *(int32_t *)v = 1; return 0; }
        if (!strcmp(t, "0") || !strcasecmp(t, "false") || !strcasecmp(t, "off")) { *(int32_t *)v = 0; return 0; }
        *why = "expected 0/1";
        return 2;
    default: {
        int n = 0;
        while (p->enums[n]) n++;
        for (int i = 0; i < n; i++)
            if (!strcasecmp(t, p->enums[i])) { *(int32_t *)v = i; return 0; }
        long i = strtol(t, &end, 10);
        if (end != t && !*end && i >= 0 && i < n) { *(int32_t *)v = (int32_t)i; return 0; }
        *why = "unknown enum value";
        return 4;
    }
    }
}

static void publish(uint32_t groups)
{
    if (groups & G_CAL) analog_apply_cal(&g_cfg.cal);
    if (groups & (G_PROT | G_CAL)) protect_apply(&g_cfg.prot, &g_cfg.cal);
    if (groups & (G_SAMP | G_PROT)) sampler_apply(&g_cfg.samp, &g_cfg.prot, (groups & G_SAMP) != 0);
    if (groups & G_PWM) pwm_apply(&g_cfg.pwm);
}

void params_apply_all(void) { publish(G_PWM | G_PROT | G_SAMP | G_CTRL | G_CAL); }

int params_set(int argc, char **argv, char *out, size_t outlen, const char **why, uint32_t *groups_out)
{
    static cfg_t tmp;                    /* too large for the stack */
    if (argc < 2 || (argc % 2)) { *why = "usage: set <name> <value> [<name> <value> ...]"; return 2; }
    tmp = g_cfg;
    bool running = pwm_state() != PWM_IDLE;
    uint32_t groups = 0;
    for (int i = 0; i < argc; i += 2) {
        const param_t *p = param_find(argv[i]);
        if (!p) { *why = argv[i]; return 3; }
        if (p->flags & PF_RO) { *why = argv[i]; return 5; }
        if (running && !(p->flags & PF_LIVE)) { *why = "only while stopped"; return 6; }
        if (running && control_owns(p->name)) { *why = "owned by the controller (ctrl=pi)"; return 6; }
        int32_t old = 0;
        if (p->type == PT_E) old = *(int32_t *)pptr(p, &tmp);
        int e = param_parse(p, &tmp, argv[i + 1], why);
        if (e) return e;
        /* parameter-specific rules */
        if (!strncmp(p->name, "leg_", 4) && running) {
            int32_t nw = *(int32_t *)pptr(p, &tmp);
            if (nw != old && (nw == LEG_LOW || old == LEG_LOW)) { *why = "'low' only while stopped"; return 6; }
        }
        if (!strcmp(p->name, "fstart") && tmp.pwm.fstart != 0.0f && tmp.pwm.fstart < FREQ_MIN_HZ) {
            *why = "fstart must be 0 or >= 3000"; return 4;
        }
        if (!strcmp(p->name, "ps_ab")) {
            tmp.pwm.ph[0] = (180.0f - tmp.pwm.ps_ab) * 0.5f;
            tmp.pwm.ph[1] = -(180.0f - tmp.pwm.ps_ab) * 0.5f;
        }
        groups |= p->group;
    }
    if (tmp.prot.vbus_min >= tmp.prot.vbus_max) { *why = "vbus_min must be < vbus_max"; return 4; }
    if (tmp.pwm.dt_hs < tmp.pwm.dt_min || tmp.pwm.dt_ls < tmp.pwm.dt_min) {
        *why = "dt_hs/dt_ls below dt_min (shoot-through guard; lower dt_min deliberately)";
        return 4;
    }
    {
        float lo, hi;
        if (!control_limits(&tmp.ctrl, &lo, &hi)) { *why = "ctrl_min/ctrl_max leave no range for this actuator"; return 4; }
    }
    /* re-initialise the controller only when what it controls changes (setpoint, gain and
     * limit changes keep its state) */
    bool ctrl_reinit = tmp.ctrl.mode != g_cfg.ctrl.mode || tmp.ctrl.act != g_cfg.ctrl.act ||
                       tmp.ctrl.meas != g_cfg.ctrl.meas;

    g_cfg = tmp;
    publish(groups);
    if (ctrl_reinit) control_reset();
    if (groups_out) *groups_out = groups;

    size_t o = 0;
    out[0] = 0;
    for (int i = 0; i < argc && o < outlen; i += 2) {
        char vb[24];
        const param_t *p = param_find(argv[i]);
        int n = snprintf(out + o, outlen - o, "%s%s=%s", o ? " " : "", p->name, param_format(p, &g_cfg, vb, sizeof vb));
        if (n < 0) break;
        o += (size_t)n;
    }
    return 0;
}
