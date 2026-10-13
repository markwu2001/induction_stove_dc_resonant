/* cli.c - ASCII line protocol. See docs/protocol.md for the contract. */
#include "cli.h"
#include "cfg.h"
#include "params.h"
#include "pwm.h"
#include "protect.h"
#include "analog.h"
#include "sampler.h"
#include "control.h"
#include "uart.h"
#include "sys.h"
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include "stm32g4xx_ll_gpio.h"

#define LINE_MAX 255
#define ARGV_MAX 48

static char s_line[LINE_MAX + 1];
static int s_len;
static bool s_overflow;
static bool s_rxbad;               /* the line being received is damaged */
static const char *s_tag;            /* current request tag or NULL */
static uint32_t s_cfg_seq = 1;

static meas_t s_meas;
static bool s_have_meas;
static const sweep_t *s_sweep;       /* valid until the main loop takes the next sweep */

uint32_t cli_cfg_seq(void) { return s_cfg_seq; }

void cli_set_meas(const meas_t *m, const sweep_t *s)
{
    s_meas = *m;
    s_have_meas = true;
    s_sweep = s;
}

void cli_init(void)
{
    s_len = 0;
    sampler_new_epoch(s_cfg_seq);
}

/* ---------------- reply helpers ---------------- */
static void end_line(void)
{
    if (s_tag) uart_printf(" @%s\n", s_tag);
    else uart_puts("\n");
}

static void ok(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
static void ok(const char *fmt, ...)
{
    char buf[400];
    uart_puts("OK");
    if (fmt && *fmt) {
        va_list ap;
        va_start(ap, fmt);
        vsnprintf(buf, sizeof buf, fmt, ap);
        va_end(ap);
        uart_puts(" ");
        uart_puts(buf);
    }
    end_line();
}

static void err(int code, const char *msg)
{
    uart_printf("ERR %d %s", code, msg ? msg : "");
    end_line();
}

static void kv_f(const char *k, float v) { uart_printf(" %s=%.6g", k, (double)v); }
static void kv_u(const char *k, uint32_t v) { uart_printf(" %s=%lu", k, (unsigned long)v); }
static void kv_s(const char *k, const char *v) { uart_printf(" %s=%s", k, v); }

/* ---------------- commands ---------------- */
static const char *state_name(void)
{
    if (protect_latched() && pwm_state() == PWM_IDLE) return "fault";
    switch (pwm_state()) {
    case PWM_PRECHARGE: return "precharge";
    case PWM_RUN: return "run";
    default: return "idle";
    }
}

static void cmd_info(int argc, char **argv)
{
    uint32_t uid[3];
    sys_uid(uid);
    uint32_t optr = FLASH->OPTR;
    const char *note = protect_boot_note();
    uart_puts("OK");
    kv_s("fw", FW_NAME);
    kv_s("ver", FW_VERSION);
    kv_s("git", FW_GIT_REV);
    {   /* __DATE__ is "Mmm dd yyyy" (with spaces); values must not contain spaces */
        char b[24];
        snprintf(b, sizeof b, "%s_%s", __DATE__, __TIME__);
        for (char *q = b; *q; q++) if (*q == ' ') *q = '_';
        uart_printf(" build=%s", b);
    }
    kv_s("mcu", "STM32G431CB");
    uart_printf(" rev=0x%04lx", (unsigned long)(DBGMCU->IDCODE >> 16));
    uart_printf(" uid=%08lx%08lx%08lx", (unsigned long)uid[2], (unsigned long)uid[1], (unsigned long)uid[0]);
    kv_u("hse", sys_using_hse() ? 1u : 0u);
    kv_u("sysclk", SystemCoreClock);
    kv_u("baud", UART_BAUD);
    kv_s("reset", sys_reset_cause_str());
    uart_printf(" optr=0x%08lx", (unsigned long)optr);
    kv_u("boot_from_flash", ((optr & FLASH_OPTR_nSWBOOT0) == 0 && (optr & FLASH_OPTR_nBOOT0)) ? 1u : 0u);
    if (note && *note) {
        uart_puts(" note=");
        for (const char *p = note; *p; p++) uart_write(*p == ' ' ? "_" : p, 1);
    }
    end_line();
    (void)argc; (void)argv;
}

static void cmd_help(int argc, char **argv)
{
    static const char *const lines[] = {
        "ping | info | help | list | tlist | get <p>.. | set <p> <v>.. | t",
        "start | stop | clear | fault | cal | wave [raw] | stats | regs | reset",
        "pinscan [n]  (gate-pin levels vs period position, for timing checks)",
        "requests may be prefixed with @<tag>; see docs/protocol.md",
    };
    for (size_t i = 0; i < sizeof lines / sizeof lines[0]; i++) uart_printf("%s\n", lines[i]);
    ok(NULL);
    (void)argc; (void)argv;
}

static void cmd_list(int argc, char **argv)
{
    char v[24];
    for (size_t i = 0; i < g_nparams; i++) {
        const param_t *p = &g_params[i];
        static const char tc[] = { 'f', 'i', 'b', 'e' };
        uart_printf("P name=%s type=%c access=%s live=%d value=%s", p->name, tc[p->type],
                    (p->flags & PF_RO) ? "ro" : "rw", (p->flags & PF_LIVE) ? 1 : 0,
                    param_format(p, &g_cfg, v, sizeof v));
        if (p->type == PT_F || p->type == PT_I) uart_printf(" min=%.6g max=%.6g", (double)p->min, (double)p->max);
        else uart_puts(" min=- max=-");
        uart_printf(" unit=%s", (p->unit && *p->unit) ? p->unit : "-");
        if (p->type == PT_E) {
            uart_puts(" enum=");
            for (int k = 0; p->enums[k]; k++) uart_printf("%s%s", k ? "|" : "", p->enums[k]);
        }
        uart_printf(" desc=\"%s\"\n", p->desc);
    }
    ok("n=%u", (unsigned)g_nparams);
    (void)argc; (void)argv;
}

static void cmd_get(int argc, char **argv)
{
    if (argc < 2) { err(2, "usage: get <name> [<name> ...]"); return; }
    for (int i = 1; i < argc; i++)
        if (!param_find(argv[i])) { err(3, argv[i]); return; }
    uart_puts("OK");
    char v[24];
    for (int i = 1; i < argc; i++) {
        const param_t *p = param_find(argv[i]);
        uart_printf(" %s=%s", p->name, param_format(p, &g_cfg, v, sizeof v));
    }
    end_line();
}

static void cmd_set(int argc, char **argv)
{
    static char out[400];
    const char *why = "";
    uint32_t groups = 0;
    int e = params_set(argc - 1, argv + 1, out, sizeof out, &why, &groups);
    if (e) { err(e, why); return; }
    if (groups & ~(uint32_t)(G_CTRL | G_PROT)) {   /* controller and protection settings do not affect the measurement */
        s_cfg_seq++;
        sampler_new_epoch(s_cfg_seq);
    }
    ok("%s", out);
}

static const struct { const char *k, *u, *d; } s_tkeys[] = {
    { "state", "", "idle|precharge|run|fault" }, { "faults", "hex", "latched fault bitmask" },
    { "ms", "ms", "uptime" }, { "vbus", "V", "DC bus" }, { "t_ntc", "degC", "power stage NTC" },
    { "t_mcu", "degC", "MCU die" }, { "vdda", "V", "analog supply" }, { "pot", "", "potentiometer 0..1" },
    { "btn", "", "button pressed" }, { "f", "Hz", "applied frequency" }, { "period", "counts", "period in 170 MHz counts" },
    { "dt_hs", "ns", "applied high-side deadtime" }, { "dt_ls", "ns", "applied low-side deadtime" },
    { "ph_a", "deg", "applied phase A" }, { "ph_b", "deg", "applied phase B" }, { "ph_c", "deg", "applied phase C" },
    { "ia", "A", "latest valid leg A current" }, { "ib", "A", "latest valid leg B current" },
    { "ic", "A", "latest valid leg C current" }, { "sweep", "", "completed sweep counter" },
    { "sweep_ok", "", "last sweep taken with the current settings" }, { "i1", "A", "tank current fundamental (peak)" },
    { "lag", "deg", "impedance angle (current lag)" },
    { "lag_ref", "deg", "ref leg current lag behind its rising edge (0..180 = ZVS)" },
    { "irms", "A", "rms of valid tank current samples" },
    { "ipk", "A", "max abs valid tank current sample" }, { "icomm_r", "A", "ref leg current at its rising edge" },
    { "icomm_f", "A", "ref leg current at its falling edge" }, { "fit_rms", "A", "fit residual" },
    { "fit_n", "", "observations in fit" }, { "v1", "V", "ideal tank voltage fundamental (peak)" },
    { "z", "ohm", "v1/i1" }, { "power", "W", "0.5*v1*i1*cos(lag)" }, { "ctrl_u", "", "controller output" },
    { "isr_us", "us", "worst-case ISR time since last read" },
};

static void cmd_tlist(int argc, char **argv)
{
    for (size_t i = 0; i < sizeof s_tkeys / sizeof s_tkeys[0]; i++)
        uart_printf("T name=%s unit=%s desc=\"%s\"\n", s_tkeys[i].k, *s_tkeys[i].u ? s_tkeys[i].u : "-", s_tkeys[i].d);
    ok("n=%u", (unsigned)(sizeof s_tkeys / sizeof s_tkeys[0]));
    (void)argc; (void)argv;
}

static void cmd_t(int argc, char **argv)
{
    pwm_status_t ps;
    pwm_get_status(&ps, true);
    sampler_latest_t l;
    sampler_get_latest(&l);
    sampler_stats_t ss;
    sampler_get_stats(&ss, true);

    uart_puts("OK");
    kv_s("state", state_name());
    uart_printf(" faults=0x%lx", (unsigned long)protect_latched());
    kv_u("ms", sys_millis());
    kv_f("vbus", analog_vbus());
    kv_f("t_ntc", analog_t_ntc());
    kv_f("t_mcu", analog_t_mcu());
    kv_f("vdda", analog_vdda());
    kv_f("pot", analog_pot());
    kv_u("btn", LL_GPIO_IsInputPinSet(PIN_BUTTON) ? 0u : 1u);
    kv_f("f", ps.f);
    kv_u("period", ps.state == PWM_IDLE ? 0u : ps.period);
    kv_f("dt_hs", ps.dt_hs_ns);
    kv_f("dt_ls", ps.dt_ls_ns);
    kv_f("ph_a", ps.ph[0]);
    kv_f("ph_b", ps.ph[1]);
    kv_f("ph_c", ps.ph[2]);
    static const char *const ik[NUM_LEGS] = { "ia", "ib", "ic" };
    for (int x = 0; x < NUM_LEGS; x++) {
        bool fresh = l.valid_seq[x] && (l.seq - l.valid_seq[x]) < 4096u && ps.state != PWM_IDLE;
        float i = analog_leg_current(x, ps.state == PWM_IDLE ? l.raw[g_leg_ich[x]] : l.raw_valid_i[x]);
        kv_f(ik[x], (ps.state == PWM_IDLE || fresh) ? i : NAN);
    }
    const meas_t *m = &s_meas;
    kv_u("sweep", ss.sweeps);
    kv_u("sweep_ok", (s_have_meas && m->valid && s_sweep && s_sweep->epoch == s_cfg_seq && ps.state == PWM_RUN &&
                      !ps.slewing) ? 1u : 0u);
    bool mv = s_have_meas && ps.state == PWM_RUN;
    kv_f("i1", mv ? m->i1 : NAN);
    kv_f("lag", mv ? m->lag : NAN);
    kv_f("lag_ref", mv ? m->lag_ref : NAN);
    kv_f("irms", mv ? m->irms : NAN);
    kv_f("ipk", mv ? m->ipk : NAN);
    kv_f("icomm_r", mv ? m->icomm_r : NAN);
    kv_f("icomm_f", mv ? m->icomm_f : NAN);
    kv_f("fit_rms", mv ? m->fit_rms : NAN);
    kv_u("fit_n", mv ? (uint32_t)m->fit_n : 0u);
    kv_f("v1", mv ? m->v1 : NAN);
    kv_f("z", mv ? m->z : NAN);
    kv_f("power", mv ? m->power : NAN);
    kv_f("ctrl_u", control_output());
    uint32_t cyc = ps.isr_max_cycles > ss.isr_max_cycles ? ps.isr_max_cycles : ss.isr_max_cycles;
    kv_f("isr_us", (float)cyc / (float)(SYSCLK_HZ / 1000000u));
    end_line();
    (void)argc; (void)argv;
}

static void cmd_start(int argc, char **argv)
{
    const char *why = "";
    int e = protect_check_start(&why);
    if (!e) e = pwm_start(&why);
    if (e) { err(e, why); return; }
    control_reset();
    s_have_meas = false;                     /* new run: old measurements are not current */
    s_cfg_seq++;
    sampler_new_epoch(s_cfg_seq);
    ok("state=run");
    (void)argc; (void)argv;
}

static void cmd_stop(int argc, char **argv)
{
    pwm_stop();
    control_reset();
    ok("state=%s", state_name());
    (void)argc; (void)argv;
}

/* Debug: 'test brk' fires a software TIM1 break (BG) to exercise the break -> ISR -> fault
 * chain. Harmless: it can only switch the outputs off. */
static void cmd_test(int argc, char **argv)
{
    if (argc > 1 && !strcmp(argv[1], "brk")) {
        TIM1->EGR = TIM_EGR_BG;
        sys_delay_us(10);
        ok("faults=0x%lx", (unsigned long)protect_latched());
        return;
    }
    err(2, "usage: test brk");
}

static void cmd_clear(int argc, char **argv)
{
    uint32_t r = protect_clear();
    ok("faults=0x%lx", (unsigned long)r);
    (void)argc; (void)argv;
}

static void cmd_fault(int argc, char **argv)
{
    uint32_t lat = protect_latched(), act = protect_active();
    for (int b = 0; b < FAULT_COUNT; b++) {
        uart_printf("F name=%s active=%d latched=%d count=%lu info=0x%lx\n", protect_fault_name(b),
                    (act >> b) & 1u ? 1 : 0, (lat >> b) & 1u ? 1 : 0,
                    (unsigned long)protect_fault_count(b), (unsigned long)protect_fault_info(b));
    }
    ok("faults=0x%lx", (unsigned long)lat);
    (void)argc; (void)argv;
}

static void cmd_cal(int argc, char **argv)
{
    if (pwm_state() != PWM_IDLE) { err(6, "only while stopped"); return; }
    if (!analog_calibrate_offsets()) { err(8, "implausible zero readings (current flowing? amplifier fault?)"); return; }
    protect_apply(&g_cfg.prot, &g_cfg.cal);
    ok("ia0=%.5f ib0=%.5f ic0=%.5f", (double)g_cfg.cal.i_zero[0], (double)g_cfg.cal.i_zero[1], (double)g_cfg.cal.i_zero[2]);
    (void)argc; (void)argv;
}

static void cmd_wave(int argc, char **argv)
{
    const sweep_t *s = s_sweep;
    if (!s) { err(8, "no sweep yet (bridge must be running)"); return; }
    bool raw = (argc > 1 && !strcmp(argv[1], "raw"));
    float T = (float)s->period;
    float dpos[NCH];
    /* pos_deg is the ia sampling instant; dpos = each channel's offset from it */
    for (int c = 0; c < NCH; c++) dpos[c] = (float)(g_ch_offset_counts[c] - g_ch_offset_counts[CH_IA]) * 360.0f / T;
    int epoch_ok = s->epoch == s_cfg_seq ? 1 : 0;
    uart_printf("W n=%u period_counts=%lu freq=%.6g sweep=%lu transient=%d epoch_ok=%d cols=pos_deg,ia,ib,ic,va,vb,vc,vbus%s dpos=0,%.5g,%.5g,%.5g,%.5g,%.5g,%.5g,%.5g\n",
                s->n, (unsigned long)s->period, (double)((float)TIM_CLK_HZ / T), (unsigned long)s->id,
                1 - epoch_ok, epoch_ok, raw ? ",valid" : "",
                (double)dpos[CH_IA], (double)dpos[CH_IB], (double)dpos[CH_IC], (double)dpos[CH_VA],
                (double)dpos[CH_VB], (double)dpos[CH_VC], (double)dpos[CH_VBUS]);
    for (int k = 0; k < s->n; k++) {
        /* report positions inside the requested window [samp_start, samp_start + 360) so that a
         * zoom across 0 deg comes out monotonic (e.g. -10..10 instead of 0..10, 350..360) */
        float pos = sampler_pos_deg(s, k, CH_IA);
        float nom = (s->start + (float)k * s->step) * 360.0f;     /* nominal position */
        pos = nom + remainderf(pos - nom, 360.0f);
        const uint16_t *r = s->raw[k];
        if (raw) {
            uart_printf("%.4f,%u,%u,%u,%u,%u,%u,%u,%u\n", (double)pos, r[CH_IA], r[CH_IB], r[CH_IC],
                        r[CH_VA], r[CH_VB], r[CH_VC], r[CH_VBUS], s->valid[k]);
        } else {
            float i[NUM_LEGS];
            for (int x = 0; x < NUM_LEGS; x++)
                i[x] = (s->valid[k] & (1u << x)) ? analog_leg_current(x, r[g_leg_ich[x]]) : NAN;
            uart_printf("%.4f,%.4g,%.4g,%.4g,%.4g,%.4g,%.4g,%.4g\n", (double)pos, (double)i[0], (double)i[1],
                        (double)i[2], (double)analog_vph_from_raw(r[CH_VA]), (double)analog_vph_from_raw(r[CH_VB]),
                        (double)analog_vph_from_raw(r[CH_VC]), (double)analog_vbus_from_raw(r[CH_VBUS]));
        }
    }
    ok("n=%u", s->n);
}

static void cmd_stats(int argc, char **argv)
{
    pwm_status_t ps;
    pwm_get_status(&ps, false);
    sampler_stats_t ss;
    sampler_get_stats(&ss, false);
    ok("periods=%lu overruns=%lu conversions=%lu sweeps=%lu aborted=%lu gaps=%lu late=%lu stalls=%lu p=%lu/%lu/%lu/%lu isr_up_us=%.2f isr_adc_us=%.2f rx_overruns=%lu tx_free=%u stack_free=%lu",
       (unsigned long)ps.periods, (unsigned long)ps.overruns, (unsigned long)ss.conversions, (unsigned long)ss.sweeps,
       (unsigned long)ss.aborted, (unsigned long)ss.gaps, (unsigned long)ss.late, (unsigned long)ss.stalls, (unsigned long)ss.p_imm, (unsigned long)ss.p_pre, (unsigned long)ss.p_rearm, (unsigned long)ss.p_reprog,
       (double)((float)ps.isr_max_cycles / 170.0f), (double)((float)ss.isr_max_cycles / 170.0f),
       (unsigned long)uart_rx_overruns(), (unsigned)uart_tx_free(), (unsigned long)sys_stack_free());
    (void)argc; (void)argv;
}

static void cmd_regs(int argc, char **argv)
{
    uart_printf("TIM1 CR1=%08lx CR2=%08lx CCMR1=%08lx CCMR2=%08lx CCER=%08lx ARR=%lu CCR=%lu,%lu,%lu RCR=%lu BDTR=%08lx DTR2=%08lx AF1=%08lx SR=%08lx DIER=%08lx\n",
                TIM1->CR1, TIM1->CR2, TIM1->CCMR1, TIM1->CCMR2, TIM1->CCER, TIM1->ARR, TIM1->CCR1, TIM1->CCR2,
                TIM1->CCR3, TIM1->RCR, TIM1->BDTR, TIM1->DTR2, TIM1->AF1, TIM1->SR, TIM1->DIER);
    uart_printf("TIM8 CR1=%08lx CR2=%08lx SMCR=%08lx CCMR1=%08lx CCMR2=%08lx CCER=%08lx CNT=%lu CCR1=%lu CCR4=%lu BDTR=%08lx\n",
                TIM8->CR1, TIM8->CR2, TIM8->SMCR, TIM8->CCMR1, TIM8->CCMR2, TIM8->CCER, TIM8->CNT, TIM8->CCR1,
                TIM8->CCR4, TIM8->BDTR);
    uart_printf("ADC1 CR=%08lx CFGR=%08lx ISR=%08lx JSQR=%08lx SQR1=%08lx  ADC2 CR=%08lx JSQR=%08lx  CCR=%08lx\n",
                ADC1->CR, ADC1->CFGR, ADC1->ISR, ADC1->JSQR, ADC1->SQR1, ADC2->CR, ADC2->JSQR, ADC12_COMMON->CCR);
    uart_printf("OPAMP CSR=%08lx,%08lx,%08lx  COMP CSR=%08lx,%08lx,%08lx,%08lx\n", OPAMP1->CSR, OPAMP2->CSR,
                OPAMP3->CSR, COMP1->CSR, COMP2->CSR, COMP3->CSR, COMP4->CSR);
    uart_printf("DAC1 MCR=%08lx DHR1=%lu DHR2=%lu  DAC3 MCR=%08lx DHR1=%lu DHR2=%lu\n", DAC1->MCR, DAC1->DHR12R1,
                DAC1->DHR12R2, DAC3->MCR, DAC3->DHR12R1, DAC3->DHR12R2);
    ok(NULL);
    (void)argc; (void)argv;
}

/* Sample the six gate pins + sync against the TIM8 period position.
 * bit0 HS_A(PA8) bit1 LS_A(PC13) bit2 HS_B(PA9) bit3 LS_B(PA12) bit4 HS_C(PA10) bit5 LS_C(PB15) bit6 SYNC(PA15)
 * Output: "S <pos_hex>:<bits_hex> ..." lines (16 per line), then OK with the period. */
static void cmd_pinscan(int argc, char **argv)
{
    int n = (argc > 1) ? atoi(argv[1]) : 4000;
    if (n < 16) n = 16;
    if (n > 20000) n = 20000;
    pwm_status_t ps;
    pwm_get_status(&ps, false);
    enum { BURST = 16 };
    uint16_t pos[BURST];
    uint8_t bits[BURST];
    uint32_t seed = DWT->CYCCNT;
    for (int done = 0; done < n; done += BURST) {
        /* random delay so that samples land at quasi-random positions in the period */
        seed = seed * 1664525u + 1013904223u;
        sys_delay_us(1u + (seed >> 26));
        uint32_t pm = irq_save();
        for (int i = 0; i < BURST; i++) {
            uint32_t c = TIM8->CNT;
            uint32_t a = GPIOA->IDR, b = GPIOB->IDR, cc = GPIOC->IDR;
            pos[i] = (uint16_t)c;
            bits[i] = (uint8_t)(((a >> 8) & 1u) | (((cc >> 13) & 1u) << 1) | (((a >> 9) & 1u) << 2) |
                                (((a >> 12) & 1u) << 3) | (((a >> 10) & 1u) << 4) | (((b >> 15) & 1u) << 5) |
                                (((a >> 15) & 1u) << 6));
            for (volatile int d = 0; d < 7; d++) {}
        }
        irq_restore(pm);
        uart_puts("S");
        for (int i = 0; i < BURST; i++) uart_printf(" %x:%x", pos[i], bits[i]);
        uart_puts("\n");
    }
    ok("n=%d period=%lu", n, (unsigned long)(ps.state == PWM_IDLE ? 0u : ps.period));
}

static void cmd_reset(int argc, char **argv)
{
    pwm_stop();
    ok(NULL);
    uart_flush();
    NVIC_SystemReset();
    (void)argc; (void)argv;
}

static void cmd_ping(int argc, char **argv) { ok("pong"); (void)argc; (void)argv; }

typedef struct { const char *name; void (*fn)(int, char **); } cmd_entry_t;
static const cmd_entry_t s_cmds[] = {
    { "ping", cmd_ping }, { "info", cmd_info }, { "help", cmd_help }, { "list", cmd_list },
    { "get", cmd_get }, { "set", cmd_set }, { "t", cmd_t }, { "tlist", cmd_tlist },
    { "start", cmd_start }, { "stop", cmd_stop }, { "clear", cmd_clear }, { "fault", cmd_fault },
    { "cal", cmd_cal }, { "wave", cmd_wave }, { "stats", cmd_stats }, { "regs", cmd_regs },
    { "pinscan", cmd_pinscan }, { "reset", cmd_reset }, { "test", cmd_test },
};

static bool tag_ok(const char *t)
{
    size_t n = strlen(t);
    if (n < 1 || n > 12) return false;
    for (size_t i = 0; i < n; i++) {
        char c = t[i];
        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || c == '_')) return false;
    }
    return true;
}

static void execute(char *line)
{
    char *argv[ARGV_MAX];
    int argc = 0;
    bool too_many = false;
    for (char *p = strtok(line, " \t"); p; p = strtok(NULL, " \t")) {
        if (argc == ARGV_MAX) { too_many = true; break; }
        argv[argc++] = p;
    }
    s_tag = NULL;
    if (argc && argv[0][0] == '@') {
        if (tag_ok(argv[0] + 1)) s_tag = argv[0] + 1;
        else { err(2, "bad tag"); return; }
        for (int i = 1; i < argc; i++) argv[i - 1] = argv[i];
        argc--;
    }
    if (!argc) { if (s_tag) err(1, "empty"); return; }
    if (too_many) { err(2, "too many arguments"); return; }
    for (size_t i = 0; i < sizeof s_cmds / sizeof s_cmds[0]; i++) {
        if (!strcmp(argv[0], s_cmds[i].name)) {
            s_cmds[i].fn(argc, argv);
            return;
        }
    }
    err(1, argv[0]);
}

void cli_poll(void)
{
    int c;
    if (uart_take_rx_lost()) s_rxbad = true;
    while ((c = uart_getc()) >= 0) {
        if (c == '\r') continue;
        if (c == 0) { s_rxbad = true; continue; }   /* UART error marker */
        if (c == '\n') {
            protect_comm_feed();
            if (s_rxbad) {
                s_tag = NULL;
                err(2, "rx error, line discarded");
            } else if (s_overflow) {
                s_tag = NULL;
                err(2, "line too long");
            } else {
                s_line[s_len] = 0;
                protect_set_busy(true);    /* own output time is not host silence */
                execute(s_line);
                protect_set_busy(false);
            }
            s_len = 0;
            s_overflow = false;
            s_rxbad = false;
            if (uart_take_rx_lost()) s_rxbad = true;
            continue;
        }
        if (s_len < LINE_MAX) s_line[s_len++] = (char)c;
        else s_overflow = true;
    }
}
