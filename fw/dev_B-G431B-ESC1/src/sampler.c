/* sampler.c - equivalent-time sampler (TIM8 + ADC injected ISR). See sampler.h.
 *
 * Trigger generation: TIM8 is reset by every TIM1 update (start of a switching period) and
 * its CH4 runs in output-compare TOGGLE mode; TRGO2 = OC4REFC and the ADC injected trigger
 * is configured for BOTH edges. A trigger therefore happens exactly when TIM8_CNT == CCR4,
 * never because of a write: writing CCR4 = c makes the next trigger happen at count c,
 * later in this period if c is still ahead of the counter, otherwise in the next period.
 * Parking CCR4 at 0xFFFF (never reached, the period is < 65000 counts) stops triggers.
 *
 * Rate limit: every trigger is scheduled at least MIN_GAP after the end of the previous
 * conversion; if the wanted position comes too soon it is parked and re-armed from the
 * period hook one or more periods later. This bounds the ADC ISR rate (~110 kHz) whatever
 * the switching frequency.
 *
 * Protection samples: when the sweep window is only part of the period it may never fall
 * inside a leg's low-side window, which would leave that leg without software OCP. Then
 * every PROT_EVERY-th trigger goes to the middle of a conducting leg's window instead
 * (round robin); those samples are only used for protection and the live readings.
 */
#include "sampler.h"
#include "protect.h"
#include "sys.h"
#include <string.h>
#include <math.h>
#include "stm32g4xx_ll_bus.h"
#include "stm32g4xx_ll_gpio.h"
#include "stm32g4xx_ll_tim.h"

#define CCR_PARK       0xFFFFu
#define IDLE_CCR4      1000u
#define MIN_GAP_COUNTS 1020u   /* 6 us from the end of a conversion to the next trigger */
#define REG_GAP_COUNTS 1870u   /* 11 us: room for a slow regular conversion (VREFINT, VTS) */
#define PROT_EVERY     4u      /* partial window: 1 protection sample per 4 triggers */

typedef struct {
    uint16_t n;
    bool partial;         /* window shorter than a period */
    float start;          /* fraction of a period */
    float step;           /* fraction per index */
    uint32_t settle;
    uint32_t blank;       /* counts */
    int32_t lead;         /* counts: CCR4 match -> rank-1 sampling instant (may be negative) */
    uint16_t i_lo[NUM_LEGS], i_hi[NUM_LEGS];  /* SW OCP thresholds (raw) */
    uint16_t vbus_hi;     /* SW VBUS OV threshold (raw) */
} scfg_t;

static scfg_t s_c;
static samp_cfg_t s_samp_user;
static prot_cfg_t s_prot_user;
static cal_t s_cal_user;

/* ISR state. The TIM1 update ISR and the ADC ISR share NVIC priority 1 and never preempt
 * each other; main-loop code touches this state only with IRQs masked. */
static volatile bool s_run, s_sync;
static pwm_timing_t s_tm;
static uint32_t s_gen;
static uint32_t s_settle_left;
static bool s_armed;
static uint16_t s_count;
static uint32_t s_trig_p;         /* period position (counts) of the rank-1 sample of the armed trigger */
static uint16_t s_trig_idx;       /* sweep index of the armed / parked / next sweep trigger */
static bool s_trig_valid;         /* a trigger is armed in CCR4 */
static bool s_trig_prot;          /* the armed trigger is a protection sample */
static bool s_rearm_prot;         /* the parked trigger is a protection sample */
static uint8_t s_prot_cnt, s_prot_leg, s_trig_prot_leg;
static uint32_t s_next_ok;        /* DWT stamp before which no trigger may fire (rate limit) */
static volatile bool s_gap_req;
static uint32_t s_rearm_in;       /* periods until a parked trigger is re-armed (0 = none) */
static uint32_t s_idle_periods;   /* periods without a conversion while armed */
static uint32_t s_last_conv;      /* DWT stamp of the last conversion (ISR entry) */

/* Per-leg window (period counts, for that leg's current channel) in which a sample shows the
 * real leg current: low-side FET on and not within i_blank after its turn-on. */
static struct { uint32_t start, len; uint8_t always; } s_win[NUM_LEGS];

static sweep_t s_buf[3];
static int s_fill = 0, s_ready = -1, s_reading = -1;
static uint32_t s_sweep_id;
static uint32_t s_epoch;

static sampler_latest_t s_latest;
static sampler_stats_t s_stats;

/* ---------------- windows ---------------- */
RAMFUNC static void rebuild_windows(void)
{
    uint32_t T = s_tm.period;
    for (int x = 0; x < NUM_LEGS; x++) {
        s_win[x].always = 0;
        s_win[x].len = 0;
        s_win[x].start = 0;
        if (T == 0) continue;
        uint8_t mode = s_tm.mode[x];
        if (mode == LEG_LOW) { s_win[x].always = 1; continue; }
        if (mode != LEG_PWM) continue;
        uint32_t low_len = (s_tm.rise[x] + T - s_tm.fall[x]) % T;    /* OCxREF low interval */
        uint32_t skip = s_tm.dt_ls + s_c.blank;
        if (skip >= low_len) continue;
        s_win[x].start = (s_tm.fall[x] + skip) % T;
        s_win[x].len = low_len - skip;
    }
}

/* ---------------- configuration ---------------- */
static uint16_t clamp_raw(float v)
{
    if (v < 0.0f) return 0;
    if (v > 4095.0f) return 4095;
    return (uint16_t)v;
}

static void rebuild(bool restart)
{
    scfg_t c;
    const samp_cfg_t *sc = &s_samp_user;
    c.n = (uint16_t)(sc->n < 8 ? 8 : (sc->n > SAMP_N_MAX ? SAMP_N_MAX : sc->n));
    c.partial = sc->span_deg < 359.9f;
    c.start = sc->start_deg / 360.0f;
    c.step = (sc->span_deg / 360.0f) / (float)c.n;
    c.settle = (uint32_t)(sc->settle < 0 ? 0 : sc->settle);
    c.blank = (uint32_t)lroundf(sc->i_blank_ns * (float)TIM_CLK_HZ * 1e-9f);
    c.lead = (int32_t)lroundf(sc->adc_lat_ns * (float)TIM_CLK_HZ * 1e-9f);
    const float v_per_raw = ADC_VREF_V / ADC_FULL_SCALE;
    /* The PGA output saturates about 0.1-0.15 V from the rails: keep both SW-OCP thresholds
     * inside the reachable range so that a saturated reading always trips. */
    const float raw_min = 0.15f / v_per_raw, raw_max = (ADC_VREF_V - 0.15f) / v_per_raw;
    for (int x = 0; x < NUM_LEGS; x++) {
        float zero = s_cal_user.i_zero[x] / v_per_raw;
        float d = s_prot_user.ocp_sw / s_cal_user.i_gain[x] / v_per_raw;
        float lo = zero - d, hi = zero + d;
        if (lo < raw_min) lo = raw_min;
        if (hi > raw_max) hi = raw_max;
        c.i_lo[x] = clamp_raw(lo);
        c.i_hi[x] = clamp_raw(hi);
    }
    c.vbus_hi = clamp_raw(s_prot_user.vbus_max / s_cal_user.vbus_gain / v_per_raw);

    uint32_t pm = irq_save();
    s_c = c;
    if (s_trig_idx >= c.n) s_trig_idx = 0;
    /* any measurement-relevant change restarts the current sweep (protection thresholds
     * alone do not affect the data) */
    if (restart) {
        if (s_armed) { s_armed = false; s_stats.aborted++; }
        s_settle_left = c.settle;
    }
    rebuild_windows();
    irq_restore(pm);
}

void sampler_apply(const samp_cfg_t *c, const prot_cfg_t *p, bool restart)
{
    s_samp_user = *c;
    s_prot_user = *p;
    rebuild(restart);
}

void sampler_apply_cal(const cal_t *c)
{
    s_cal_user = *c;
    rebuild(true);
}

/* ---------------- init ---------------- */
void sampler_init(void)
{
    cfg_t d;
    cfg_defaults(&d);
    s_samp_user = d.samp;
    s_prot_user = d.prot;
    s_cal_user = d.cal;
    rebuild(true);

    LL_APB2_GRP1_EnableClock(LL_APB2_GRP1_PERIPH_TIM8);
    LL_APB2_GRP1_ForceReset(LL_APB2_GRP1_PERIPH_TIM8);
    LL_APB2_GRP1_ReleaseReset(LL_APB2_GRP1_PERIPH_TIM8);
    DBGMCU->APB2FZ |= DBGMCU_APB2FZ_DBG_TIM8_STOP;

    TIM8->PSC = 0;
    TIM8->ARR = 0xFFFF;
    TIM8->CR1 = 0;                                    /* up, no ARR preload, URS = 0 */
    /* Reset slave mode on ITR0 = TIM1_TRGO (TIM1 update) */
    TIM8->SMCR = (0u << TIM_SMCR_TS_Pos) | (4u << TIM_SMCR_SMS_Pos);
    /* TRGO2 = OC4REFC (MMS2 = 0111) -> ADC injected trigger on both edges */
    TIM8->CR2 = (7u << TIM_CR2_MMS2_Pos);
    /* CH4: toggle on match, no preload (written on the fly) */
    LL_TIM_OC_SetMode(TIM8, LL_TIM_CHANNEL_CH4, LL_TIM_OCMODE_TOGGLE);
    LL_TIM_OC_DisablePreload(TIM8, LL_TIM_CHANNEL_CH4);
    TIM8->CCR4 = IDLE_CCR4;
    /* CH1: scope sync on PA15, PWM mode 2 with preload; forced low while idle */
    LL_TIM_OC_SetMode(TIM8, LL_TIM_CHANNEL_CH1, LL_TIM_OCMODE_FORCED_INACTIVE);
    LL_TIM_OC_EnablePreload(TIM8, LL_TIM_CHANNEL_CH1);
    TIM8->CCR1 = CCR_PARK;
    TIM8->CCER = TIM_CCER_CC1E;
    TIM8->BDTR = TIM_BDTR_MOE;                        /* outputs on, no break, no deadtime */
    TIM8->EGR = TIM_EGR_UG;
    TIM8->SR = 0;
    TIM8->CR1 |= TIM_CR1_CEN;

    LL_GPIO_SetPinOutputType(PIN_SYNC_OUT, LL_GPIO_OUTPUT_PUSHPULL);
    LL_GPIO_SetPinSpeed(PIN_SYNC_OUT, LL_GPIO_SPEED_FREQ_HIGH);
    LL_GPIO_SetPinPull(PIN_SYNC_OUT, LL_GPIO_PULL_NO);
    LL_GPIO_SetAFPin_8_15(PIN_SYNC_OUT, LL_GPIO_AF_2);
    LL_GPIO_SetPinMode(PIN_SYNC_OUT, LL_GPIO_MODE_ALTERNATE);
}

/* ---------------- trigger programming (ISR context) ---------------- */
/* Bring v into [0, T) assuming -T <= v < 2T (true for every use below); no division */
static inline uint32_t wrap1(int32_t v, uint32_t T)
{
    if (v < 0) v += (int32_t)T;
    else if (v >= (int32_t)T) v -= (int32_t)T;
    return (uint32_t)v;
}

/* rank-1 sampling position of sweep index idx */
static inline uint32_t sweep_pos(uint16_t idx)
{
    float frac = s_c.start + (float)idx * s_c.step;
    frac -= ffloorf(frac);                                   /* [0, 1) */
    uint32_t T = s_tm.period;
    return wrap1((int32_t)s_tm.t_ref + iroundf(frac * (float)T), T);
}

/* rank-1 sampling position of the next protection sample, or false if no leg needs one */
static inline bool prot_pos(uint32_t *p_out)
{
    uint32_t T = s_tm.period;
    for (int k = 0; k < NUM_LEGS; k++) {
        int x = (s_prot_leg + k) % NUM_LEGS;
        uint32_t q;
        if (s_win[x].always) q = s_tm.t_ref;
        else if (s_win[x].len) q = s_win[x].start + s_win[x].len / 2u;
        else continue;
        s_trig_prot_leg = (uint8_t)x;        /* advanced only when this sample completes */
        int32_t p = (int32_t)(q % T) - (int32_t)g_ch_offset_counts[g_leg_ich[x]];
        *p_out = wrap1(p, T);
        return true;
    }
    return false;
}

/* Arm a trigger whose rank-1 sample falls at period position p, no earlier than min_gap
 * counts from now. */
RAMFUNC static void program_at(uint32_t p, bool prot, uint32_t min_gap)
{
    uint32_t T = s_tm.period;
    uint32_t ccr = wrap1((int32_t)p - s_c.lead, T);          /* |lead| < T */
    if (ccr == 0) ccr = 1;                                   /* avoid the match at reset */
    uint32_t cnt = TIM8->CNT;
    if (cnt >= T) cnt = T - 1u;
    /* distance from now to the next occurrence of CNT == ccr */
    uint32_t d = (ccr > cnt) ? ccr - cnt : (T - cnt) + ccr;
    if (d >= min_gap) {
        TIM8->CCR4 = ccr;
        s_trig_p = p;
        s_trig_prot = prot;
        s_trig_valid = true;
        s_rearm_in = 0;
        s_stats.p_imm++;
        return;
    }
    /* too soon: park, and re-arm from the period hook so that the trigger falls at least
     * min_gap from now: at period n+j the distance is (T - cnt) + (j - 1) * T + ccr */
    TIM8->CCR4 = CCR_PARK;
    s_trig_valid = false;
    s_rearm_prot = prot;
    uint32_t d1 = (T - cnt) + ccr;
    s_rearm_in = (d1 >= min_gap) ? 1u : 1u + (min_gap - d1 + T - 1u) / T;
    /* the period hook of the current period has not run yet (ADC ISR served first):
     * its decrement belongs to this period */
    if (s_run && (TIM1->SR & TIM_SR_UIF)) s_rearm_in++;
    s_stats.p_rearm++;
}

/* Schedule the next trigger: a protection sample every PROT_EVERY triggers when the sweep
 * window is partial, otherwise the sweep position s_trig_idx. */
RAMFUNC static void program_next(uint32_t min_gap, bool prot_allowed)
{
    uint32_t p;
    if (prot_allowed && s_c.partial && ++s_prot_cnt >= PROT_EVERY && prot_pos(&p)) {
        s_prot_cnt = 0;
        program_at(p, true, min_gap);
        return;
    }
    program_at(sweep_pos(s_trig_idx), false, min_gap);
}

RAMFUNC static uint8_t valid_mask(uint32_t p)
{
    uint8_t m = 0;
    uint32_t T = s_tm.period;
    for (int x = 0; x < NUM_LEGS; x++) {
        if (s_win[x].always) { m |= (uint8_t)(1u << x); continue; }
        if (!s_win[x].len) continue;
        uint32_t q = p + g_ch_offset_counts[g_leg_ich[x]];
        if (q >= T) q -= T;
        int32_t d = (int32_t)q - (int32_t)s_win[x].start;
        if (d < 0) d += (int32_t)T;
        if ((uint32_t)d < s_win[x].len) m |= (uint8_t)(1u << x);
    }
    return m;
}

/* ---------------- ADC ISR ---------------- */
RAMFUNC void ADC1_2_IRQHandler(void)
{
    uint32_t t0 = DWT->CYCCNT;
    if (!(ADC1->ISR & ADC_ISR_JEOS)) {
        ADC1->ISR = ADC_ISR_JEOC;
        return;
    }
    uint16_t raw[NCH];
    raw[CH_IA]   = (uint16_t)ADC1->JDR1;
    raw[CH_VBUS] = (uint16_t)ADC1->JDR2;
    raw[CH_VC]   = (uint16_t)ADC1->JDR3;
    raw[CH_NTC]  = (uint16_t)ADC1->JDR4;
    raw[CH_IB]   = (uint16_t)ADC2->JDR1;
    raw[CH_IC]   = (uint16_t)ADC2->JDR2;
    raw[CH_VA]   = (uint16_t)ADC2->JDR3;
    raw[CH_VB]   = (uint16_t)ADC2->JDR4;
    ADC1->ISR = ADC_ISR_JEOS | ADC_ISR_JEOC;
    ADC2->ISR = ADC_ISR_JEOS | ADC_ISR_JEOC;

    uint32_t seq = s_latest.seq + 1u;
    memcpy(s_latest.raw, raw, sizeof raw);
    s_latest.seq = seq;
    s_stats.conversions++;
    s_last_conv = t0;

    if (!s_run || !s_sync || !s_trig_valid) goto out;
    s_idle_periods = 0;
    s_trig_valid = false;

    {
        uint32_t p = s_trig_p;
        bool prot = s_trig_prot;
        uint16_t idx = s_trig_idx;
        uint8_t mask = valid_mask(p);

        /* Fast software protection on samples that represent real shunt current */
        for (int x = 0; x < NUM_LEGS; x++) {
            if (!(mask & (1u << x))) continue;
            uint16_t r = raw[g_leg_ich[x]];
            s_latest.raw_valid_i[x] = r;
            s_latest.valid_seq[x] = seq;
            if (r <= s_c.i_lo[x] || r >= s_c.i_hi[x]) {
                protect_trip_from_isr(FAULT_OCP_SW, (uint32_t)x);
                goto out;
            }
        }
        if (raw[CH_VBUS] > s_c.vbus_hi) {
            protect_trip_from_isr(FAULT_OV_SW, raw[CH_VBUS]);
            goto out;
        }

        if (prot) {
            s_stats.prot_samples++;
            s_prot_leg = (uint8_t)((s_trig_prot_leg + 1u) % NUM_LEGS);   /* next leg */
        } else {
            if (s_armed && idx < s_c.n) {
                sweep_t *b = &s_buf[s_fill];
                uint32_t T = s_tm.period;
                uint32_t rel = wrap1((int32_t)p - (int32_t)s_tm.t_ref, T);
                b->pos[idx] = (uint16_t)((float)rel * 65536.0f / (float)T);
                memcpy(b->raw[idx], raw, sizeof raw);
                b->valid[idx] = mask;
                if (++s_count >= s_c.n) {
                    b->id = ++s_sweep_id;
                    s_ready = s_fill;
                    int nf = 0;
                    while (nf == s_ready || nf == s_reading) nf++;
                    s_fill = nf;
                    s_armed = false;
                    s_stats.sweeps++;
                }
            }
            uint16_t nx = (uint16_t)(idx + 1u);
            s_trig_idx = (nx >= s_c.n) ? 0 : nx;
        }

        if (TIM8->CNT < p) s_stats.late++;    /* conversion ended after the period boundary */

        uint32_t gap = MIN_GAP_COUNTS;
        if (s_gap_req) {                       /* leave room for a slow regular conversion */
            s_gap_req = false;
            gap = REG_GAP_COUNTS;
            s_stats.gaps++;
        }
        s_next_ok = t0 + gap;                  /* also honoured by re-arms from the period hook */
        program_next(gap, !prot);
    }
out:
    {
        uint32_t dt = DWT->CYCCNT - t0;
        if (dt > s_stats.isr_max_cycles) s_stats.isr_max_cycles = dt;
    }
}

/* ---------------- hooks from pwm.c ---------------- */
void sampler_on_start(const pwm_timing_t *t)
{
    uint32_t pm = irq_save();
    s_tm = *t;
    s_gen = t->gen;
    s_run = true;
    s_sync = false;
    s_armed = false;
    s_count = 0;
    s_trig_valid = false;
    s_trig_prot = false;
    s_rearm_prot = false;
    s_trig_idx = 0;
    s_prot_cnt = 0;
    s_rearm_in = 0;
    s_idle_periods = 0;
    s_gap_req = false;
    s_next_ok = DWT->CYCCNT;              /* no rate-limit wait left over from an earlier run */
    s_settle_left = s_c.settle;
    for (int x = 0; x < NUM_LEGS; x++) s_latest.valid_seq[x] = 0;   /* no stale "fresh" currents */
    rebuild_windows();
    TIM8->CCR4 = CCR_PARK;                /* no triggers until synchronized to TIM1 */
    TIM8->CCR1 = t->t_ref;                /* sync output from the second period on */
    LL_TIM_OC_SetMode(TIM8, LL_TIM_CHANNEL_CH1, LL_TIM_OCMODE_PWM2);
    irq_restore(pm);
}

RAMFUNC void sampler_on_period(const pwm_timing_t *t, bool changed)
{
    if (!s_run) return;
    bool reprogram = false;
    if (changed || t->gen != s_gen) {
        s_tm = *t;
        rebuild_windows();
        TIM8->CCR1 = t->t_ref;            /* sync edge at 0 deg (preloaded) */
        s_gen = t->gen;
        if (s_armed) { s_armed = false; s_stats.aborted++; }
        s_settle_left = s_c.settle;
        /* the armed position belongs to the old timing (it may even lie beyond the new,
         * shorter period and never be reached): re-arm it for the new timing */
        reprogram = true;
    } else if (s_settle_left) {
        s_settle_left--;
    }
    if (s_rearm_in && --s_rearm_in == 0) reprogram = true;
    /* stall guard: armed, but nothing converted for several periods */
    if (s_trig_valid && ++s_idle_periods > 4u) {
        s_stats.stalls++;
        reprogram = true;
    }
    if (!s_sync) {
        s_sync = true;
        reprogram = true;
    }
    if (!s_armed && s_settle_left == 0) {
        sweep_t *b = &s_buf[s_fill];
        b->n = s_c.n;
        b->period = t->period;
        b->t_ref = t->t_ref;
        b->tm = *t;
        b->epoch = s_epoch;
        b->start = s_c.start;
        b->step = s_c.step;
        s_count = 0;
        s_armed = true;
    }
    if (reprogram) {
        s_stats.p_reprog++;
        s_idle_periods = 0;
        /* still honour the rate limit relative to the last conversion */
        int32_t left = (int32_t)(s_next_ok - DWT->CYCCNT);   /* DWT cycles == TIM8 counts */
        /* a stamp older than half the 25 s DWT wrap reads as far in the future: never wait
         * longer than the largest gap ever requested */
        uint32_t gap = left <= 0 ? 0u : ((uint32_t)left > REG_GAP_COUNTS ? REG_GAP_COUNTS : (uint32_t)left);
        bool prot = s_rearm_prot && !s_trig_valid;
        s_rearm_prot = false;
        uint32_t p;
        if (prot && prot_pos(&p)) program_at(p, true, gap);
        else program_at(sweep_pos(s_trig_idx), false, gap);
    }
}

void sampler_on_stop(void)
{
    uint32_t pm = irq_save();
    s_run = false;
    s_sync = false;
    s_armed = false;
    s_trig_valid = false;
    s_rearm_in = 0;
    TIM8->CCR4 = IDLE_CCR4;
    LL_TIM_OC_SetMode(TIM8, LL_TIM_CHANNEL_CH1, LL_TIM_OCMODE_FORCED_INACTIVE);
    irq_restore(pm);
}

void sampler_new_epoch(uint32_t epoch)
{
    uint32_t pm = irq_save();
    s_epoch = epoch;
    if (s_armed) { s_armed = false; s_stats.aborted++; }
    s_settle_left = s_c.settle;
    irq_restore(pm);
}

void sampler_restart(void)
{
    uint32_t pm = irq_save();
    if (s_armed) { s_armed = false; s_stats.aborted++; }
    s_ready = -1;                          /* a completed sweep not yet taken predates the change */
    s_settle_left = s_c.settle;
    irq_restore(pm);
}

void sampler_request_gap(void)
{
    if (s_run) s_gap_req = true;
}

/* ---------------- main-loop API ---------------- */
const sweep_t *sampler_take_sweep(void)
{
    const sweep_t *r = NULL;
    uint32_t pm = irq_save();
    if (s_ready >= 0) {             /* the previously taken buffer is released only now */
        s_reading = s_ready;
        s_ready = -1;
        r = &s_buf[s_reading];
    }
    irq_restore(pm);
    return r;
}

void sampler_get_latest(sampler_latest_t *l)
{
    uint32_t pm = irq_save();
    *l = s_latest;
    irq_restore(pm);
}

void sampler_get_stats(sampler_stats_t *s, bool reset_max)
{
    uint32_t pm = irq_save();
    *s = s_stats;
    if (reset_max) s_stats.isr_max_cycles = 0;
    irq_restore(pm);
}

float sampler_pos_deg(const sweep_t *s, int k, int ch)
{
    return (float)s->pos[k] * (360.0f / 65536.0f) +
           (float)g_ch_offset_counts[ch] * 360.0f / (float)s->period;
}
