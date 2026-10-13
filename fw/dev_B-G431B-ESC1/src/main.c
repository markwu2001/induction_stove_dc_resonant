/* main.c - B-G431B-ESC1 resonant-tank test firmware.
 *
 * Interrupt priorities (lower = more urgent):
 *   0  TIM1 break (hardware over-current / over-voltage / system break)
 *   1  TIM1 update (per-period modulator update), ADC1_2 (equivalent-time sampler)
 *   4  USART2 RX     5  DMA TX     6  SysTick
 * Everything else (command parsing, measurements, control, slow protection) runs in the
 * main loop below. The IWDG resets the MCU if the main loop stalls; at reset the gate
 * pins float and the L6387 input pull-downs keep every FET off.
 */
#include "sys.h"
#include "uart.h"
#include "cfg.h"
#include "params.h"
#include "pwm.h"
#include "protect.h"
#include "analog.h"
#include "sampler.h"
#include "meas.h"
#include "control.h"
#include "cli.h"
#include <string.h>
#include "stm32g4xx_ll_bus.h"
#include "stm32g4xx_ll_gpio.h"

static void board_early_init(void)
{
    /* ES0431 2.1.3: store immediately before exception return can vector to the wrong ISR */
    SCnSCB->ACTLR |= SCnSCB_ACTLR_DISDEFWBUF_Msk;
    /* UCPD dead-battery pull-downs off (they act on PB4 = USART2_RX / PB6) */
    PWR->CR3 |= PWR_CR3_UCPD_DBDIS;
    /* ES0431 2.2.6: backup domain may miss its reset after a brown-out. PC13 (TIM1_CH1N)
     * belongs to that domain, so reset it explicitly after a BOR. */
    if (sys_reset_flags() & RCC_CSR_BORRSTF) {
        PWR->CR1 |= PWR_CR1_DBP;
        RCC->BDCR = RCC_BDCR_BDRST;
        (void)RCC->BDCR;
        RCC->BDCR = 0;
    }
    LL_AHB2_GRP1_EnableClock(LL_AHB2_GRP1_PERIPH_GPIOA | LL_AHB2_GRP1_PERIPH_GPIOB | LL_AHB2_GRP1_PERIPH_GPIOC);
    LL_GPIO_ResetOutputPin(PIN_LED);
    LL_GPIO_SetPinMode(PIN_LED, LL_GPIO_MODE_OUTPUT);
}

static const char *state_str(void)
{
    if (pwm_state() == PWM_RUN) return "run";
    if (pwm_state() == PWM_PRECHARGE) return "precharge";
    return protect_latched() ? "fault" : "idle";
}

static void led_update(uint32_t now)
{
    bool on;
    if (protect_latched()) on = (now / 100u) & 1u;            /* 5 Hz blink */
    else if (pwm_state() != PWM_IDLE) on = true;              /* solid */
    else on = (now % 1000u) < 50u;                            /* heartbeat */
    if (on) LL_GPIO_SetOutputPin(PIN_LED);
    else LL_GPIO_ResetOutputPin(PIN_LED);
}

/* Slow periodic work (~1 kHz): also run from inside blocking UART writes so that long
 * outputs never hold off the protection checks. Must not print. */
static uint32_t s_bg_last_ms;
static void background_poll(void)
{
    uint32_t now = sys_millis();
    if (now == s_bg_last_ms) return;
    s_bg_last_ms = now;
    analog_poll();
    protect_poll();
    led_update(now);
}

int main(void)
{
    sys_clock_init();
    board_early_init();
    cfg_defaults(&g_cfg);
    uart_init(UART_BAUD);

    protect_init();        /* DACs + comparators before the TIM1 break is enabled */
    pwm_init();            /* TIM1, gate pins driven low */
    sampler_init();        /* TIM8 trigger + sync output */
    analog_init();         /* OPAMPs + ADCs, injected conversions armed */
    params_apply_all();

    sys_delay_ms(30);
    bool cal_ok = analog_calibrate_offsets();
    protect_apply(&g_cfg.prot, &g_cfg.cal);
    cli_init();
    /* write-protect the CCM pages that hold the ISR code: a stray write or a stack overflow
     * into them faults (HardFault -> outputs off) instead of corrupting the ISRs */
    {
        extern uint8_t _sccmram, _eccmram;
        uint32_t first = ((uint32_t)&_sccmram - 0x10000000u) / 1024u;
        uint32_t last = ((uint32_t)&_eccmram - 0x10000000u + 1023u) / 1024u;   /* exclusive */
        uint32_t mask = 0;
        for (uint32_t pg = first; pg < last && pg < 10u; pg++) mask |= 1u << pg;
        SYSCFG->SWPR = mask;
    }
    sys_wdg_init(250);
    uart_set_idle_hook(background_poll);

    uart_printf("\n!BOOT fw=%s ver=%s git=%s reset=%s hse=%d cal=%d note=%s\n", FW_NAME, FW_VERSION, FW_GIT_REV,
                sys_reset_cause_str(), sys_using_hse() ? 1 : 0, cal_ok ? 1 : 0,
                *protect_boot_note() ? protect_boot_note() : "-");

    const char *last_state = "";
    meas_t m;
    for (;;) {
        sys_wdg_kick();
        cli_poll();

        const sweep_t *s = sampler_take_sweep();
        if (s) {
            meas_process(s, &g_cfg.samp, &m);
            cli_set_meas(&m, s);
            /* a sweep taken before the last measurement-relevant 'set' is not used for control */
            if (s->epoch == cli_cfg_seq()) control_step(&m);
        }

        uint32_t now = sys_millis();
        background_poll();

        uint32_t nf = protect_take_new();
        if (nf) {
            for (int b = 0; b < FAULT_COUNT; b++) {
                if (nf & (1u << b))
                    uart_printf("!FAULT name=%s info=0x%lx faults=0x%lx ms=%lu\n", protect_fault_name(b),
                                (unsigned long)protect_fault_info(b), (unsigned long)protect_latched(),
                                (unsigned long)now);
            }
        }
        const char *st = state_str();
        if (strcmp(st, last_state) != 0) {
            if (*last_state) uart_printf("!STATE state=%s ms=%lu\n", st, (unsigned long)now);
            last_state = st;
        }
    }
}
