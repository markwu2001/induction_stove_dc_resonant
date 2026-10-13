/* pwm.c - TIM1 power-stage modulator. See pwm.h for the concept.
 *
 * Register-level notes (RM0440 rev 9 / ES0431 rev 9, see docs/research_notes.md):
 *  - Toggle mode: OCxREF toggles once per counter cycle when 0 < CCRx <= ARR. UEV never
 *    resynchronizes OCxREF, so the relative polarity of the legs is fixed by their initial
 *    forced level (Force active/inactive, then Toggle) and is kept as long as every counter
 *    cycle has exactly one match. CCRx is therefore always kept in [1, ARR]; CCR = 0 would
 *    hit erratum 2.8.2 (ARR -> 0 consecutive match lost) and CCR > ARR never matches.
 *  - ARR, CCRx (OCxPE), DTG and DTGF (DTPE) are preloaded and all transfer at the same UEV.
 *    With RCR = 1 there is exactly one UEV per switching period in both modes.
 *  - CCxP/CCxNP are applied AFTER the deadtime generator, so they are never used to invert a
 *    leg (that would make both outputs active during deadtime). Inversion = initial OCxREF
 *    level (phase mode) or PWM2 instead of PWM1 (duty mode).
 *  - BDTR is written in full exactly once with LOCK = 00 so DTG stays writable; later DTG
 *    updates are a read-modify-write of BDTR done with interrupts masked (the register
 *    also holds MOE).
 *  - TIM1 is frozen (outputs disabled) when the core is halted by a debugger.
 */
#include "pwm.h"
#include "sampler.h"
#include "protect.h"
#include "sys.h"
#include <math.h>
#include <string.h>
#include <stddef.h>
#include "stm32g4xx_ll_bus.h"
#include "stm32g4xx_ll_gpio.h"
#include "stm32g4xx_ll_tim.h"

/* Break input digital filter: fDTS/4, N = 8 -> ~188 ns at 170 MHz. A genuine over-current
 * persists for much longer; switching spikes on the shunt do not. */
#define BKF_CODE        7u
#define T_COUNTS_MAX    65000u   /* TIM8 (sampler) counts the whole period in 16 bits */

typedef struct {
    uint8_t mode;               /* mod_mode_t */
    uint8_t leg[NUM_LEGS];
    uint8_t inv[NUM_LEGS];
    uint8_t dtg, dtgf;
    float freq, freq_slew, fstart, start_slew;
    float ph[NUM_LEGS], ph_slew;
    float duty[NUM_LEGS];
    float precharge_us;
} sp_t;

typedef struct {
    uint32_t arr;
    uint32_t ccr[NUM_LEGS];
    pwm_timing_t tm;
} regs_t;

/* Register update pipeline (one stage per switching period, see the update ISR):
 *   STAGE_IDLE    nothing pending
 *   STAGE_WRITE   s_next computed, its preload registers are written at the next ISR entry
 *   STAGE_ADOPT   preload registers written, active from the next UEV: adopt s_next.tm then
 *   STAGE_ADOPT_LATE  the write itself landed after a further UEV (ISR started very late):
 *                 the registers become active one UEV later, so adoption waits one more ISR.
 * The ARR/CCR write order keeps every partial state valid, so a late write can never cost a
 * toggle; it only delays the change by a period. */
enum { STAGE_IDLE = 0, STAGE_WRITE = 1, STAGE_ADOPT = 2, STAGE_ADOPT_LATE = 3 };

/* Minimum low-side on-time per period: keeps the L6387 bootstrap capacitor charged (the
 * L6387E has no UVLO on VBOOT) and leaves a window for the shunt measurement. */
#define BOOT_MIN_COUNTS   51u      /* 300 ns */
/* Live off->pwm enable: low side on for at least this long before the leg starts switching */
#define LIVE_PRECHARGE_CYCLES (20u * (SYSCLK_HZ / 1000000u))   /* 20 us */

static sp_t s_sp;                      /* published setpoints (written with IRQs masked) */
static volatile pwm_state_t s_state;
static uint8_t s_run_mode;             /* latched at start */
static uint8_t s_run_inv[NUM_LEGS];
static uint8_t s_run_leg[NUM_LEGS];    /* currently applied leg modes */
static float s_f_act;
static float s_ph_act[NUM_LEGS];
static float s_duty_act[NUM_LEGS];
static bool s_soft_start;
static uint8_t s_dtg_act, s_dtgf_act;
static regs_t s_next;                  /* next register set (see stages above) */
static pwm_timing_t s_cur;             /* timing of the period that is currently running */
static volatile uint32_t s_isr_max;
static volatile uint32_t s_periods;
static volatile uint32_t s_overruns;   /* register writes that may have straddled a UEV */
static volatile uint32_t s_resume_retries;
static volatile bool s_sp_dirty;       /* new setpoints published, not yet computed */
static volatile bool s_freq_jump;      /* apply the new frequency without slew */
static uint8_t s_stage;
static bool s_slew_active;             /* the last computation did not reach the targets */
static uint32_t s_last_compute;        /* DWT cycle stamp of the last register computation */
static volatile uint32_t s_stop_seq;   /* incremented by every pwm_stop() (start aborts on change) */
static bool s_leg_pre[NUM_LEGS];       /* leg enabled live, precharging (forced low) */
static uint32_t s_leg_pre_t0[NUM_LEGS];

/* ---------------- deadtime encoding ---------------- */
#define T_DTS_NS (1e9f / (float)TIM_CLK_HZ)   /* CKD = 00 */

uint8_t pwm_dt_encode(float ns)
{
    if (!(ns > 0.0f)) return 0;
    float t = ns / T_DTS_NS;                    /* in tDTS units */
    if (t <= 127.0f) {
        long c = lroundf(t);
        return (uint8_t)(c > 127 ? 127 : c);
    }
    if (t <= 254.0f) {                          /* (64 + DTG[5:0]) * 2 */
        long c = lroundf(t / 2.0f) - 64;
        if (c < 0) c = 0;
        if (c > 63) c = 63;
        return (uint8_t)(0x80u | (uint32_t)c);
    }
    if (t <= 504.0f) {                          /* (32 + DTG[4:0]) * 8 */
        long c = lroundf(t / 8.0f) - 32;
        if (c < 0) c = 0;
        if (c > 31) c = 31;
        return (uint8_t)(0xC0u | (uint32_t)c);
    }
    long c = lroundf(t / 16.0f) - 32;           /* (32 + DTG[4:0]) * 16 */
    if (c < 0) c = 0;
    if (c > 31) c = 31;
    return (uint8_t)(0xE0u | (uint32_t)c);
}

static inline uint32_t dt_counts(uint8_t code)
{
    if ((code & 0x80u) == 0) return code;
    if ((code & 0xC0u) == 0x80u) return (64u + (code & 0x3Fu)) * 2u;
    if ((code & 0xE0u) == 0xC0u) return (32u + (code & 0x1Fu)) * 8u;
    return (32u + (code & 0x1Fu)) * 16u;
}

float pwm_dt_decode(uint8_t code) { return (float)dt_counts(code) * T_DTS_NS; }

/* ---------------- helpers ---------------- */
static inline float approachf(float x, float target, float step)
{
    if (step <= 0.0f) return target;
    if (x < target) return (target - x > step) ? x + step : target;
    return (x - target > step) ? x - step : target;
}

static inline uint32_t clampu(int32_t v, int32_t lo, int32_t hi)
{
    if (v < lo) v = lo;
    if (v > hi) v = hi;
    return (uint32_t)v;
}

/* Compute ARR/CCRs and the timing snapshot for frequency f and the given phases/duties. */
RAMFUNC static void compute_regs(regs_t *r, uint8_t mode, float f, const float *ph, const float *duty,
                         const uint8_t *leg, const uint8_t *inv, uint8_t dtg, uint8_t dtgf)
{
    pwm_timing_t *tm = &r->tm;
    uint32_t dtls = dt_counts(dtgf);
    if (mode == MOD_PHASE) {
        /* counter cycle = half period N, ARR = N - 1. The low side of each leg conducts for
         * N - dt_ls: never let that drop below BOOT_MIN (lowers the frequency instead). */
        int32_t n = iroundf((float)TIM_CLK_HZ / (2.0f * f));
        int32_t n_min = (int32_t)(dtls + BOOT_MIN_COUNTS);
        if (n < n_min) n = n_min;
        n = (int32_t)clampu(n, 64, (int32_t)(T_COUNTS_MAX / 2u));
        r->arr = (uint32_t)n - 1u;
        tm->period = 2u * (uint32_t)n;
        tm->t_ref = ((uint32_t)n + 1u) / 2u;
        const float cnt_per_deg = (float)n * (1.0f / 180.0f);
        for (int x = 0; x < NUM_LEGS; x++) {
            int32_t c = (int32_t)tm->t_ref + iroundf(ph[x] * cnt_per_deg);
            r->ccr[x] = clampu(c, 1, n - 1);            /* never 0, never > ARR */
            if (inv[x]) {
                tm->fall[x] = r->ccr[x];
                tm->rise[x] = (uint32_t)n + r->ccr[x];
            } else {
                tm->rise[x] = r->ccr[x];
                tm->fall[x] = (uint32_t)n + r->ccr[x];
            }
            tm->mode[x] = leg[x];
        }
    } else {
        /* center-aligned: period = 2 * ARR, UEV at the valley (RCR = 1) */
        int32_t a = iroundf((float)TIM_CLK_HZ / (2.0f * f));
        a = (int32_t)clampu(a, 64, (int32_t)(T_COUNTS_MAX / 2u));
        r->arr = (uint32_t)a;
        tm->period = 2u * (uint32_t)a;
        tm->t_ref = (3u * (uint32_t)a + 1u) / 2u;      /* 3T/4: non-inverted pulse centered at 90 deg */
        /* low-side on-time = OCxREF low interval - dt_ls must stay >= BOOT_MIN:
         *   PWM1 (non-inverted): low interval = 2*(a - ccr)  ->  ccr <= a - (dt_ls + BOOT_MIN)/2
         *   PWM2 (inverted):     low interval = 2*ccr        ->  ccr >= (dt_ls + BOOT_MIN)/2 */
        int32_t lim = (int32_t)((dtls + BOOT_MIN_COUNTS + 1u) / 2u);
        for (int x = 0; x < NUM_LEGS; x++) {
            float d = duty[x];
            int32_t c = iroundf((inv[x] ? (1.0f - d) : d) * (float)a);
            if (inv[x]) { if (c < lim) c = (lim > a) ? a : lim; }
            else        { if (c > a - lim) c = (a - lim < 0) ? 0 : a - lim; }
            r->ccr[x] = clampu(c, 0, a);
            uint32_t ccr = r->ccr[x];
            uint8_t m = leg[x];
            /* OCxREF never high: the leg is effectively held low */
            if (m == LEG_PWM && ((!inv[x] && ccr == 0) || (inv[x] && ccr >= (uint32_t)a))) m = LEG_LOW;
            if (inv[x]) {               /* PWM2: high while CNT >= CCR -> centered at T/2 */
                tm->rise[x] = ccr;
                tm->fall[x] = tm->period - ccr;
            } else {                    /* PWM1: high while CNT < CCR -> centered at 0 */
                tm->rise[x] = tm->period - ccr;
                tm->fall[x] = ccr;
            }
            if (tm->rise[x] >= tm->period) tm->rise[x] -= tm->period;
            if (tm->fall[x] >= tm->period) tm->fall[x] -= tm->period;
            tm->mode[x] = m;
        }
    }
    tm->dt_hs = (uint16_t)dt_counts(dtg);
    tm->dt_ls = (uint16_t)dtls;
}

/* Write preload registers. Values become active at the next UEV. The ARR/CCR order makes
 * every intermediate combination valid (CCR <= ARR) should a UEV ever fall in between:
 * shrinking ARR -> CCRs first, growing ARR -> ARR first. */
RAMFUNC static void write_regs(const regs_t *r, uint8_t dtg, uint8_t dtgf)
{
    if (r->arr < TIM1->ARR) {
        TIM1->CCR1 = r->ccr[0];
        TIM1->CCR2 = r->ccr[1];
        TIM1->CCR3 = r->ccr[2];
        TIM1->ARR = r->arr;
    } else {
        TIM1->ARR = r->arr;
        TIM1->CCR1 = r->ccr[0];
        TIM1->CCR2 = r->ccr[1];
        TIM1->CCR3 = r->ccr[2];
    }
    if ((TIM1->DTR2 & TIM_DTR2_DTGF) != dtgf) {
        TIM1->DTR2 = (TIM1->DTR2 & ~TIM_DTR2_DTGF) | dtgf;
    }
    uint32_t pm = irq_save();
    uint32_t b = TIM1->BDTR;
    if ((b & TIM_BDTR_DTG) != dtg) {
        /* Read-modify-write keeps MOE as read. If a break cleared MOE between the read and
         * the write, the break input is level sensitive and blocks MOE while active; for a
         * very short break the BIF flag is set and the (higher priority) break ISR stops
         * everything right after we unmask. */
        TIM1->BDTR = (b & ~TIM_BDTR_DTG) | dtg;
    }
    irq_restore(pm);
}

static inline void set_ocmode(int leg, uint32_t mode)
{
    static const uint32_t ch[NUM_LEGS] = { LL_TIM_CHANNEL_CH1, LL_TIM_CHANNEL_CH2, LL_TIM_CHANNEL_CH3 };
    LL_TIM_OC_SetMode(TIM1, ch[leg], mode);
}

static const uint32_t s_ccer_bits[NUM_LEGS] = {
    TIM_CCER_CC1E | TIM_CCER_CC1NE, TIM_CCER_CC2E | TIM_CCER_CC2NE, TIM_CCER_CC3E | TIM_CCER_CC3NE,
};

static void ccer_set_leg(int leg, bool on)
{
    if (on) TIM1->CCER |= s_ccer_bits[leg];
    else    TIM1->CCER &= ~s_ccer_bits[leg];
}

/* ---------------- init ---------------- */
static void gate_pin(GPIO_TypeDef *port, uint32_t pin, uint32_t af, uint32_t speed)
{
    LL_GPIO_SetPinPull(port, pin, LL_GPIO_PULL_DOWN);
    LL_GPIO_SetPinOutputType(port, pin, LL_GPIO_OUTPUT_PUSHPULL);
    LL_GPIO_SetPinSpeed(port, pin, speed);
    if (pin <= LL_GPIO_PIN_7) LL_GPIO_SetAFPin_0_7(port, pin, af);
    else LL_GPIO_SetAFPin_8_15(port, pin, af);
    LL_GPIO_SetPinMode(port, pin, LL_GPIO_MODE_ALTERNATE);
}

void pwm_init(void)
{
    LL_APB2_GRP1_EnableClock(LL_APB2_GRP1_PERIPH_TIM1);
    LL_APB2_GRP1_ForceReset(LL_APB2_GRP1_PERIPH_TIM1);
    LL_APB2_GRP1_ReleaseReset(LL_APB2_GRP1_PERIPH_TIM1);
    LL_AHB2_GRP1_EnableClock(LL_AHB2_GRP1_PERIPH_GPIOA | LL_AHB2_GRP1_PERIPH_GPIOB | LL_AHB2_GRP1_PERIPH_GPIOC);

    /* Freeze TIM1 (outputs disabled, OSSI state) whenever the core is halted */
    DBGMCU->APB2FZ |= DBGMCU_APB2FZ_DBG_TIM1_STOP;

    TIM1->CR1 = TIM_CR1_ARPE | TIM_CR1_URS;     /* edge-aligned up, CKD = 00, stopped */
    TIM1->CR2 = (2u << TIM_CR2_MMS_Pos);        /* TRGO = update -> resets TIM8 (sampler) */
    TIM1->PSC = 0;
    TIM1->RCR = 1;                              /* one UEV per switching period */
    TIM1->ARR = 2124;                           /* 40 kHz placeholder */
    TIM1->CCR1 = TIM1->CCR2 = TIM1->CCR3 = 1062;

    /* All legs: forced inactive (low side would be on once MOE = 1), CCR preload on */
    TIM1->CCMR1 = 0;
    TIM1->CCMR2 = 0;
    for (int x = 0; x < NUM_LEGS; x++) set_ocmode(x, LL_TIM_OCMODE_FORCED_INACTIVE);
    LL_TIM_OC_EnablePreload(TIM1, LL_TIM_CHANNEL_CH1);
    LL_TIM_OC_EnablePreload(TIM1, LL_TIM_CHANNEL_CH2);
    LL_TIM_OC_EnablePreload(TIM1, LL_TIM_CHANNEL_CH3);

    /* Polarity 0 (L6387 inputs active high), all outputs enabled: with MOE = 0 and
     * OSSI = 1 they are driven to their off state (both low) by the timer. */
    TIM1->CCER = s_ccer_bits[0] | s_ccer_bits[1] | s_ccer_bits[2];

    uint8_t dtg = pwm_dt_encode(500.0f);
    /* Asymmetric deadtime with preload; must be set while CEN = 0 */
    TIM1->DTR2 = TIM_DTR2_DTAE | TIM_DTR2_DTPE | dtg;

    /* Break inputs: COMP1..COMP4 outputs, active high (BKP = 1, BKCMPxP = 0).
     * The BKIN pin source (enabled at reset) is disabled; BRK2 unused. */
    TIM1->AF1 = TIM1_AF1_BKCMP1E | TIM1_AF1_BKCMP2E | TIM1_AF1_BKCMP3E | TIM1_AF1_BKCMP4E;
    TIM1->AF2 = 0;

    /* Single full BDTR write: LOCK = 00 (keeps DTG writable), OSSI = OSSR = 1,
     * BKE = 1, BKP = 1, BKF, MOE = 0, AOE = 0, no bidirectional break. */
    TIM1->BDTR = dtg | TIM_BDTR_OSSI | TIM_BDTR_OSSR | TIM_BDTR_BKE | TIM_BDTR_BKP |
                 (BKF_CODE << TIM_BDTR_BKF_Pos);
    TIM1->CR2 &= ~(TIM_CR2_OIS1 | TIM_CR2_OIS1N | TIM_CR2_OIS2 | TIM_CR2_OIS2N |
                   TIM_CR2_OIS3 | TIM_CR2_OIS3N);

    TIM1->EGR = TIM_EGR_UG;
    TIM1->SR = 0;
    TIM1->DIER = TIM_DIER_BIE;                  /* break IRQ (handled in protect.c) */
    s_dtg_act = s_dtgf_act = dtg;

    /* Now hand the pins to TIM1: they are driven low immediately (off state). */
    gate_pin(PIN_TIM1_CH1, LL_GPIO_AF_6, LL_GPIO_SPEED_FREQ_HIGH);
    gate_pin(PIN_TIM1_CH2, LL_GPIO_AF_6, LL_GPIO_SPEED_FREQ_HIGH);
    gate_pin(PIN_TIM1_CH3, LL_GPIO_AF_6, LL_GPIO_SPEED_FREQ_HIGH);
    gate_pin(PIN_TIM1_CH2N, LL_GPIO_AF_6, LL_GPIO_SPEED_FREQ_HIGH);
    gate_pin(PIN_TIM1_CH3N, LL_GPIO_AF_4, LL_GPIO_SPEED_FREQ_HIGH);
    /* PC13 sits behind the backup-domain switch: 2 MHz / 30 pF max, low speed only */
    gate_pin(PIN_TIM1_CH1N, LL_GPIO_AF_4, LL_GPIO_SPEED_FREQ_LOW);

    NVIC_SetPriority(TIM1_UP_TIM16_IRQn, 1);
    NVIC_EnableIRQ(TIM1_UP_TIM16_IRQn);
    s_state = PWM_IDLE;
}

void pwm_apply(const pwm_cfg_t *c)
{
    sp_t n;
    memset(&n, 0, sizeof n);
    n.mode = (uint8_t)c->mode;
    for (int x = 0; x < NUM_LEGS; x++) {
        n.leg[x] = (uint8_t)c->leg[x];
        n.inv[x] = c->inv[x] ? 1u : 0u;
        n.ph[x] = c->ph[x];
        n.duty[x] = c->duty[x];
    }
    /* deadtime floor enforced here too, whatever the caller (shoot-through guard) */
    n.dtg = pwm_dt_encode(c->dt_hs > c->dt_min ? c->dt_hs : c->dt_min);
    n.dtgf = pwm_dt_encode(c->dt_ls > c->dt_min ? c->dt_ls : c->dt_min);
    n.freq = c->freq;
    n.freq_slew = c->freq_slew;
    n.fstart = c->fstart;
    n.start_slew = c->start_slew;
    n.ph_slew = c->ph_slew;
    n.precharge_us = c->precharge_us;
    uint32_t pm = irq_save();
    s_sp = n;
    s_sp_dirty = true;
    irq_restore(pm);
}

void pwm_apply_now(const pwm_cfg_t *c)
{
    pwm_apply(c);
    s_freq_jump = true;
}

pwm_state_t pwm_state(void) { return s_state; }

void pwm_stop(void)
{
    uint32_t pm = irq_save();
    TIM1->BDTR &= ~TIM_BDTR_MOE;                 /* all gates low (OSSI = 1, OIS = 0) */
    TIM1->CR1 &= ~TIM_CR1_CEN;
    TIM1->DIER &= ~TIM_DIER_UIE;
    /* Leave the counter edge-aligned and counting up. A center-aligned run may stop while
     * counting down (DIR = 1, read-only in center mode): clear CMS first, then DIR, in
     * separate writes (RM0440: never change CMS and DIR together). */
    TIM1->CR1 &= ~TIM_CR1_CMS;
    TIM1->CR1 &= ~TIM_CR1_DIR;
    for (int x = 0; x < NUM_LEGS; x++) set_ocmode(x, LL_TIM_OCMODE_FORCED_INACTIVE);
    TIM1->CCER = s_ccer_bits[0] | s_ccer_bits[1] | s_ccer_bits[2];
    TIM1->SR = ~TIM_SR_UIF;
    s_state = PWM_IDLE;
    s_stop_seq++;
    s_soft_start = false;
    s_stage = STAGE_IDLE;
    for (int x = 0; x < NUM_LEGS; x++) s_leg_pre[x] = false;
    irq_restore(pm);
    sampler_on_stop();                           /* idempotent */
}

int pwm_start(const char **why)
{
    static const char *ok = "";
    *why = ok;
    if (s_state != PWM_IDLE) { *why = "already running"; return 9; }
    const uint32_t stop_seq = s_stop_seq;    /* any pwm_stop() from here on aborts the start */

    uint32_t pm = irq_save();
    sp_t sp = s_sp;
    irq_restore(pm);

    bool any = false;
    for (int x = 0; x < NUM_LEGS; x++) if (sp.leg[x] != LEG_OFF) any = true;
    if (!any) { *why = "no leg enabled"; return 8; }

    s_run_mode = sp.mode;
    for (int x = 0; x < NUM_LEGS; x++) {
        s_run_inv[x] = sp.inv[x];
        s_run_leg[x] = sp.leg[x];
        s_ph_act[x] = sp.ph[x];
        s_duty_act[x] = sp.duty[x];
    }
    s_soft_start = (sp.fstart > 0.0f) && (sp.fstart != sp.freq);
    s_f_act = s_soft_start ? sp.fstart : sp.freq;
    s_dtg_act = sp.dtg;
    s_dtgf_act = sp.dtgf;

    /* Counter stopped, outputs off; edge-aligned up-counting first (DIR = 0), then the
     * center-aligned mode in a separate write if needed */
    TIM1->BDTR &= ~TIM_BDTR_MOE;
    TIM1->CR1 &= ~TIM_CR1_CEN;
    TIM1->CR1 &= ~TIM_CR1_CMS;
    TIM1->CR1 = TIM_CR1_ARPE | TIM_CR1_URS;
    if (s_run_mode == MOD_DUTY) TIM1->CR1 |= TIM_CR1_CMS_0;
    TIM1->RCR = 1;
    for (int x = 0; x < NUM_LEGS; x++) s_leg_pre[x] = false;
    for (int x = 0; x < NUM_LEGS; x++) set_ocmode(x, LL_TIM_OCMODE_FORCED_INACTIVE);
    uint32_t ccer = 0;
    for (int x = 0; x < NUM_LEGS; x++) if (s_run_leg[x] != LEG_OFF) ccer |= s_ccer_bits[x];
    TIM1->CCER = ccer;                            /* off legs: Hi-Z (gate-driver pull-downs) */

    compute_regs(&s_next, s_run_mode, s_f_act, s_ph_act, s_duty_act, s_run_leg, s_run_inv,
                 s_dtg_act, s_dtgf_act);
    write_regs(&s_next, s_dtg_act, s_dtgf_act);
    TIM1->CNT = 0;
    TIM1->EGR = TIM_EGR_UG;                       /* load ARR/CCR/DTG/DTGF/RCR (URS: no UIF) */

    /* Bootstrap precharge: low side of every used leg on. Everything from the last fault
     * check to MOE = 1 happens with IRQs masked, so a break ISR cannot slip in between
     * (the hardware break itself still clears MOE asynchronously, checked below). */
    pm = irq_save();
    TIM1->SR = ~(TIM_SR_BIF | TIM_SR_B2IF | TIM_SR_SBIF | TIM_SR_UIF);
    __DSB();
    if (protect_latched() || s_stop_seq != stop_seq || (TIM1->SR & (TIM_SR_BIF | TIM_SR_SBIF))) {
        irq_restore(pm);
        *why = "fault or break during start";
        pwm_stop();
        return 7;
    }
    TIM1->CCER = ccer;                            /* a stop in between would have rewritten it */
    TIM1->DIER |= TIM_DIER_BIE;
    s_state = PWM_PRECHARGE;
    TIM1->BDTR |= TIM_BDTR_MOE;
    irq_restore(pm);
    __DSB();
    uint32_t us = (uint32_t)(sp.precharge_us > 0.0f ? sp.precharge_us : 0.0f);
    uint32_t t0 = sys_cycles();
    while ((sys_cycles() - t0) < us * (SYSCLK_HZ / 1000000u)) {
        if (!(TIM1->BDTR & TIM_BDTR_MOE) || s_state != PWM_PRECHARGE || s_stop_seq != stop_seq) {
            *why = "break during precharge";
            pwm_stop();
            return 7;
        }
    }

    /* Initial OCxREF levels and run modes (off legs too; a later live enable re-derives the
     * level from the timing anyway) */
    for (int x = 0; x < NUM_LEGS; x++) {
        if (s_run_leg[x] == LEG_LOW) continue;
        if (s_run_mode == MOD_PHASE) {
            set_ocmode(x, s_run_inv[x] ? LL_TIM_OCMODE_FORCED_ACTIVE : LL_TIM_OCMODE_FORCED_INACTIVE);
            set_ocmode(x, LL_TIM_OCMODE_TOGGLE);
        } else {
            set_ocmode(x, s_run_inv[x] ? LL_TIM_OCMODE_PWM2 : LL_TIM_OCMODE_PWM1);
        }
    }

    s_cur = s_next.tm;
    s_cur.gen++;
    s_periods = 0;
    s_isr_max = 0;
    s_stage = STAGE_IDLE;             /* start values are already active (loaded by UG) */
    s_sp_dirty = false;
    s_slew_active = s_soft_start;
    s_last_compute = DWT->CYCCNT;
    sampler_on_start(&s_cur);

    pm = irq_save();
    if (!(TIM1->BDTR & TIM_BDTR_MOE) || s_state != PWM_PRECHARGE || s_stop_seq != stop_seq || protect_latched()) {
        irq_restore(pm);
        *why = "break during start";
        pwm_stop();
        return 7;
    }
    TIM1->SR = ~TIM_SR_UIF;
    TIM1->DIER |= TIM_DIER_UIE;
    s_state = PWM_RUN;
    TIM1->CR1 |= TIM_CR1_CEN;
    irq_restore(pm);
    return 0;
}

/* ---------------- period ISR ---------------- */
/* All fields except the trailing 'gen' counter */
static inline bool timing_differs(const pwm_timing_t *a, const pwm_timing_t *b)
{
    const uint32_t *x = (const uint32_t *)a, *y = (const uint32_t *)b;
    for (size_t i = 0; i < offsetof(pwm_timing_t, gen) / 4u; i++) if (x[i] != y[i]) return true;
    return false;
}

static inline bool slewing(const sp_t *sp)
{
    if (s_f_act != sp->freq) return true;
    for (int x = 0; x < NUM_LEGS; x++) if (s_ph_act[x] != sp->ph[x]) return true;
    return false;
}

/* A leg enabled while running was forced low (low side on) to charge its bootstrap. Put it
 * back into its run mode. In phase mode its OCxREF must first be set to the level it would
 * have had if it had kept toggling: high inside [rise, fall) of the running period. The
 * position comes from TIM8, which counts the period from the same UEV (a couple of counts
 * later). Returns false (try again next period) when an edge is too close. */
/* circular distance from a to b (both in [0, T)), no division */
static inline uint32_t cdist_fwd(uint32_t a, uint32_t b, uint32_t T)
{
    int32_t d = (int32_t)b - (int32_t)a;
    if (d < 0) d += (int32_t)T;
    return (uint32_t)d;
}

RAMFUNC static bool leg_resume(int x)
{
    if (s_run_mode == MOD_DUTY) {
        set_ocmode(x, s_run_inv[x] ? LL_TIM_OCMODE_PWM2 : LL_TIM_OCMODE_PWM1);
        return true;
    }
    /* Everything is precomputed so that only a few instructions separate the position
     * sample from the TOGGLE store; the position is re-sampled afterwards and the whole
     * thing is redone if an edge could have fallen inside that window. */
    const uint32_t T = s_cur.period, r = s_cur.rise[x], f = s_cur.fall[x];
    const uint32_t high_len = cdist_fwd(r, f, T);
    volatile uint32_t *ccmr = (x == 2) ? &TIM1->CCMR2 : &TIM1->CCMR1;
    const uint32_t sh = (x == 1) ? 8u : 0u;               /* OC2M sits 8 bits above OC1M/OC3M */
    const uint32_t base = *ccmr & ~(TIM_CCMR1_OC1M << sh);
    const uint32_t v_hi = base | (LL_TIM_OCMODE_FORCED_ACTIVE << sh);
    const uint32_t v_lo = base | (LL_TIM_OCMODE_FORCED_INACTIVE << sh);
    const uint32_t v_tg = base | (LL_TIM_OCMODE_TOGGLE << sh);
    const uint32_t guard = 16u;                           /* TIM8 offset + store latency */
    for (int tries = 0; tries < 3; tries++) {
        uint32_t pos = TIM8->CNT + 2u;                    /* TIM1 frame */
        if (pos >= T) break;
        bool high = cdist_fwd(r, pos, T) < high_len;
        *ccmr = high ? v_hi : v_lo;
        *ccmr = v_tg;
        uint32_t pos2 = TIM8->CNT + 2u;
        if (pos2 >= T) pos2 -= T;
        /* window [pos - guard, pos2 + guard] must not contain r or f */
        uint32_t a = (pos >= guard) ? pos - guard : pos + T - guard;
        uint32_t w = cdist_fwd(a, pos2, T) + 2u * guard;
        if (cdist_fwd(a, r, T) > w && cdist_fwd(a, f, T) > w) return true;
        s_resume_retries++;
    }
    *ccmr = v_lo;                                         /* keep precharging, retry next period */
    return false;
}

/* The register computation (~700 cycles) runs only when a setpoint changed or a slew is in
 * progress, at most once every COMPUTE_MIN_CYCLES, and never in the same ISR as a register
 * write. The pipeline (compute -> write at the next ISR entry -> adopt at the following UEV)
 * keeps the preload writes right after a UEV, far from the next one, at any frequency. */
#define COMPUTE_MIN_CYCLES 2000u

RAMFUNC void TIM1_UP_TIM16_IRQHandler(void)
{
    uint32_t t0 = DWT->CYCCNT;
    TIM1->SR = ~TIM_SR_UIF;
    if (s_state != PWM_RUN) return;

    bool changed = false;
    if (s_stage == STAGE_ADOPT) {
        /* registers written in the previous ISR became active at this UEV */
        s_stage = STAGE_IDLE;
        if (timing_differs(&s_cur, &s_next.tm)) {
            uint32_t g = s_cur.gen + 1u;
            s_cur = s_next.tm;
            s_cur.gen = g;
            changed = true;
        }
    } else if (s_stage == STAGE_ADOPT_LATE) {
        s_stage = STAGE_ADOPT;
    } else if (s_stage == STAGE_WRITE) {
        write_regs(&s_next, s_dtg_act, s_dtgf_act);
        if (TIM1->SR & TIM_SR_UIF) {             /* a further UEV passed before the write */
            s_overruns++;
            s_stage = STAGE_ADOPT_LATE;
        } else {
            s_stage = STAGE_ADOPT;
        }
    }

    /* live-enabled legs: end of their bootstrap precharge */
    for (int x = 0; x < NUM_LEGS; x++) {
        if (s_leg_pre[x] && (t0 - s_leg_pre_t0[x]) >= LIVE_PRECHARGE_CYCLES && leg_resume(x))
            s_leg_pre[x] = false;
    }

    const sp_t *sp = &s_sp;
    uint32_t since = t0 - s_last_compute;
    if (s_stage == STAGE_IDLE && (s_sp_dirty || slewing(sp)) && since >= COMPUTE_MIN_CYCLES) {
        s_sp_dirty = false;
        s_last_compute = t0;
        /* Slew steps use the real elapsed time, but a slew that starts after a quiet spell
         * gets at most one period worth of step (no catching up on idle time). */
        uint32_t cap = s_slew_active ? (uint32_t)(10u * (SYSCLK_HZ / 1000u))
                                     : (s_cur.period > COMPUTE_MIN_CYCLES ? s_cur.period : COMPUTE_MIN_CYCLES);
        if (since > cap) since = cap;
        float elapsed_ms = (float)since * (1000.0f / (float)SYSCLK_HZ);

        /* frequency, with soft start / slew limiting */
        float slew = s_soft_start ? sp->start_slew : sp->freq_slew;
        if (s_freq_jump && !s_soft_start) s_f_act = sp->freq;
        s_freq_jump = false;
        s_f_act = approachf(s_f_act, sp->freq, slew * elapsed_ms);
        if (s_soft_start && s_f_act == sp->freq) s_soft_start = false;
        if (s_f_act < FREQ_MIN_HZ) s_f_act = FREQ_MIN_HZ;
        if (s_f_act > FREQ_MAX_HZ) s_f_act = FREQ_MAX_HZ;

        float ph_step = sp->ph_slew * elapsed_ms;
        for (int x = 0; x < NUM_LEGS; x++) {
            s_ph_act[x] = approachf(s_ph_act[x], sp->ph[x], ph_step);
            s_duty_act[x] = sp->duty[x];
            /* live leg changes: only off <-> pwm, never involving 'low' */
            uint8_t want = sp->leg[x];
            if (want != s_run_leg[x] && want != LEG_LOW && s_run_leg[x] != LEG_LOW) {
                s_run_leg[x] = want;
                if (want == LEG_PWM) {
                    /* bootstrap first: low side on, switching resumes after the precharge */
                    set_ocmode(x, LL_TIM_OCMODE_FORCED_INACTIVE);
                    ccer_set_leg(x, true);
                    s_leg_pre[x] = true;
                    s_leg_pre_t0[x] = t0;
                } else {
                    /* outputs off; OCxREF keeps toggling (or stays forced if it was still
                     * precharging) - a later re-enable re-derives the level anyway */
                    ccer_set_leg(x, false);
                    s_leg_pre[x] = false;
                }
            }
        }
        s_slew_active = slewing(sp);
        s_dtg_act = sp->dtg;
        s_dtgf_act = sp->dtgf;

        compute_regs(&s_next, s_run_mode, s_f_act, s_ph_act, s_duty_act, s_run_leg, s_run_inv,
                     s_dtg_act, s_dtgf_act);
        s_stage = STAGE_WRITE;
    }

    s_periods++;
    sampler_on_period(&s_cur, changed);

    uint32_t dt = DWT->CYCCNT - t0;
    if (dt > s_isr_max) s_isr_max = dt;
}

void pwm_get_status(pwm_status_t *s, bool reset_isr_max)
{
    uint32_t pm = irq_save();
    s->state = s_state;
    s->period = s_cur.period;
    s->f = (s_state == PWM_IDLE) ? 0.0f : (float)TIM_CLK_HZ / (float)s_cur.period;
    s->dt_hs_ns = (float)s_cur.dt_hs * T_DTS_NS;
    s->dt_ls_ns = (float)s_cur.dt_ls * T_DTS_NS;
    if (s_state == PWM_IDLE) {
        s->dt_hs_ns = pwm_dt_decode(s_sp.dtg);
        s->dt_ls_ns = pwm_dt_decode(s_sp.dtgf);
    }
    for (int x = 0; x < NUM_LEGS; x++) {
        if (s_run_mode == MOD_PHASE && s_state != PWM_IDLE) {
            /* report the quantized phase actually applied */
            uint32_t n = s_cur.period / 2u;
            int32_t c = (int32_t)(s_run_inv[x] ? s_cur.fall[x] : s_cur.rise[x]);
            s->ph[x] = (float)(c - (int32_t)s_cur.t_ref) * 180.0f / (float)n;
        } else {
            s->ph[x] = s_ph_act[x];
        }
        s->duty[x] = s_duty_act[x];
    }
    s->soft_starting = s_soft_start;
    s->slewing = s_slew_active || s_soft_start || s_sp_dirty || s_stage != STAGE_IDLE;
    s->isr_max_cycles = s_isr_max;
    s->periods = s_periods;
    s->overruns = s_overruns;
    if (reset_isr_max) s_isr_max = 0;
    irq_restore(pm);
}
