/* protect.c - see protect.h */
#include "protect.h"
#include "pwm.h"
#include "analog.h"
#include "sys.h"
#include "uart.h"
#include <math.h>
#include <string.h>
#include "stm32g4xx_ll_bus.h"
#include "stm32g4xx_ll_gpio.h"
#include "stm32g4xx_ll_comp.h"
#include "stm32g4xx_ll_dac.h"

#define MCU_TEMP_MAX 105.0f

static volatile uint32_t s_latched;
static volatile uint32_t s_new;
static volatile uint32_t s_count[FAULT_COUNT];
static volatile uint32_t s_info[FAULT_COUNT];
static prot_cfg_t s_p;
static volatile uint32_t s_last_rx_ms;
static bool s_busy;
static uint32_t s_btn_ms;

/* Survives reset (not initialised by the startup code) */
#define NOTE_MAGIC 0x4E4F5445u
typedef struct { uint32_t magic; char text[44]; } boot_note_t;
static boot_note_t s_note __attribute__((section(".noinit")));
static char s_boot_note[48];

static const char *const s_names[FAULT_COUNT] = {
    "ocp_hw", "ovp_hw", "brk", "ocp_sw", "uv", "ov_sw", "ot_ntc", "ot_mcu",
    "comm", "clock", "sysbrk", "estop", "internal",
};

const char *protect_fault_name(int bit) { return (bit >= 0 && bit < FAULT_COUNT) ? s_names[bit] : "?"; }
uint32_t protect_fault_count(int bit) { return s_count[bit]; }
uint32_t protect_fault_info(int bit) { return s_info[bit]; }
uint32_t protect_latched(void) { return s_latched; }
const char *protect_boot_note(void) { return s_boot_note; }

static void note_set(const char *t)
{
    s_note.magic = NOTE_MAGIC;
    strncpy(s_note.text, t, sizeof s_note.text - 1);
    s_note.text[sizeof s_note.text - 1] = 0;
    for (char *p = s_note.text; *p; p++) if (*p == ' ') *p = '_';   /* key=value safe */
}

void protect_trip_from_isr(uint32_t fault, uint32_t info)
{
    pwm_stop();
    uint32_t pm = irq_save();
    s_latched |= fault;
    s_new |= fault;
    for (int b = 0; b < FAULT_COUNT; b++) {
        if (fault & (1u << b)) { s_count[b]++; s_info[b] = info; }
    }
    irq_restore(pm);
}

/* ---------------- init ---------------- */
static uint32_t volts_to_code(float v)
{
    float c = v / ADC_VREF_V * 4095.0f + 0.5f;
    if (c < 0.0f) c = 0.0f;
    if (c > 4095.0f) c = 4095.0f;
    return (uint32_t)c;
}

static void comp_cfg(COMP_TypeDef *c, uint32_t inm)
{
    LL_COMP_ConfigInputs(c, inm, LL_COMP_INPUT_PLUS_IO1);
    LL_COMP_SetInputHysteresis(c, LL_COMP_HYSTERESIS_10MV);
    LL_COMP_SetOutputPolarity(c, LL_COMP_OUTPUTPOL_NONINVERTED);
    LL_COMP_SetOutputBlankingSource(c, LL_COMP_BLANKINGSRC_NONE);
    LL_COMP_Enable(c);
}

void protect_init(void)
{
    if (s_note.magic == NOTE_MAGIC) {
        strncpy(s_boot_note, s_note.text, sizeof s_boot_note - 1);
        s_note.magic = 0;
    }

    LL_APB2_GRP1_EnableClock(LL_APB2_GRP1_PERIPH_SYSCFG);
    /* Route Cortex-M4 LOCKUP and flash ECC errors to the TIM1 system break (set-once bits);
     * the HSE clock security system is always routed. */
    SYSCFG->CFGR2 |= SYSCFG_CFGR2_CLL | SYSCFG_CFGR2_ECCL;
    LL_AHB2_GRP1_EnableClock(LL_AHB2_GRP1_PERIPH_DAC1 | LL_AHB2_GRP1_PERIPH_DAC3 | LL_AHB2_GRP1_PERIPH_GPIOC);

    /* Internal-only DAC channels (MODE = 011: on-chip peripherals, buffer off -> PA4/PA5
     * are NOT driven), HFSEL for AHB > 160 MHz. MODE/HFSEL only writable with EN = 0. */
    DAC1->CR = 0;
    DAC3->CR = 0;
    DAC1->MCR = DAC_MCR_HFSEL_1 | (3u << DAC_MCR_MODE1_Pos) | (3u << DAC_MCR_MODE2_Pos);
    DAC3->MCR = DAC_MCR_HFSEL_1 | (3u << DAC_MCR_MODE1_Pos) | (3u << DAC_MCR_MODE2_Pos);
    DAC1->CR = DAC_CR_EN1 | DAC_CR_EN2;
    DAC3->CR = DAC_CR_EN1 | DAC_CR_EN2;
    uint32_t t0 = sys_millis();
    while (((DAC1->SR & (DAC_SR_DAC1RDY | DAC_SR_DAC2RDY)) != (DAC_SR_DAC1RDY | DAC_SR_DAC2RDY) ||
            (DAC3->SR & (DAC_SR_DAC1RDY | DAC_SR_DAC2RDY)) != (DAC_SR_DAC1RDY | DAC_SR_DAC2RDY)) &&
           sys_millis() - t0 < 5u) {}

    cfg_t d;
    cfg_defaults(&d);
    protect_apply(&d.prot, &d.cal);              /* thresholds before the comparators run */
    sys_delay_us(10);

    comp_cfg(COMP1, LL_COMP_INPUT_MINUS_DAC3_CH1);
    comp_cfg(COMP2, LL_COMP_INPUT_MINUS_DAC1_CH2);
    comp_cfg(COMP3, LL_COMP_INPUT_MINUS_DAC1_CH1);
    comp_cfg(COMP4, LL_COMP_INPUT_MINUS_DAC3_CH2);
    sys_delay_us(10);                            /* tSTART 5 us */

    /* E-stop button PC10: active low, external 10k pull-up on the daughterboard */
    LL_GPIO_SetPinPull(PIN_BUTTON, LL_GPIO_PULL_UP);
    LL_GPIO_SetPinMode(PIN_BUTTON, LL_GPIO_MODE_INPUT);

    NVIC_SetPriority(TIM1_BRK_TIM15_IRQn, 0);
    NVIC_EnableIRQ(TIM1_BRK_TIM15_IRQn);
    s_last_rx_ms = sys_millis();
}

void protect_apply(const prot_cfg_t *p, const cal_t *c)
{
    s_p = *p;
    /* OCP: comparator node = OPAMP zero / PGA gain + K_DIV * Rs * I */
    uint32_t code[NUM_LEGS];
    for (int x = 0; x < NUM_LEGS; x++) {
        float v0 = c->i_zero[x] / CS_PGA_GAIN;
        code[x] = volts_to_code(v0 + CS_K_DIV * SHUNT_OHM * p->ocp_hw);
    }
    DAC3->DHR12R1 = code[0];                    /* COMP1, leg A */
    DAC1->DHR12R2 = code[1];                    /* COMP2, leg B */
    DAC3->DHR12R2 = code[2];                    /* COMP4, leg C */
    DAC1->DHR12R1 = volts_to_code(p->ovp_hw / c->vbus_gain);   /* COMP3, VBUS */
}

uint32_t protect_active(void)
{
    uint32_t a = 0;
    if (LL_COMP_ReadOutputLevel(COMP1) || LL_COMP_ReadOutputLevel(COMP2) || LL_COMP_ReadOutputLevel(COMP4))
        a |= FAULT_OCP_HW;
    if (LL_COMP_ReadOutputLevel(COMP3)) a |= FAULT_OVP_HW;
    if (LL_GPIO_IsInputPinSet(PIN_BUTTON) == 0) a |= FAULT_ESTOP;
    return a;
}

/* ---------------- TIM1 break ---------------- */
void TIM1_BRK_TIM15_IRQHandler(void)
{
    uint32_t sr = TIM1->SR;
    if (!(sr & (TIM_SR_BIF | TIM_SR_B2IF | TIM_SR_SBIF))) return;
    pwm_kill();
    uint32_t f = 0, info = 0;
    if (LL_COMP_ReadOutputLevel(COMP1)) { f |= FAULT_OCP_HW; info |= 1u; }
    if (LL_COMP_ReadOutputLevel(COMP2)) { f |= FAULT_OCP_HW; info |= 2u; }
    if (LL_COMP_ReadOutputLevel(COMP4)) { f |= FAULT_OCP_HW; info |= 4u; }
    if (LL_COMP_ReadOutputLevel(COMP3)) { f |= FAULT_OVP_HW; info |= 8u; }
    if (sr & TIM_SR_SBIF) f |= FAULT_SYSBRK;
    if (!f) f = FAULT_BRK;                       /* pulse already gone (filtered spike) */
    protect_trip_from_isr(f, info);
    TIM1->SR = ~(TIM_SR_BIF | TIM_SR_B2IF | TIM_SR_SBIF);
    __DSB();
    /* The flags cannot be cleared while the break input is still active: mask the
     * interrupt to avoid an interrupt storm; protect_poll() re-enables it. */
    if (TIM1->SR & (TIM_SR_BIF | TIM_SR_B2IF | TIM_SR_SBIF)) TIM1->DIER &= ~TIM_DIER_BIE;
}

void NMI_Handler(void)
{
    pwm_kill();
    if (RCC->CIFR & RCC_CIFR_CSSF) {
        RCC->CICR = RCC_CICR_CSSC;
        note_set("hse clock failure (css)");
    } else {
        note_set("nmi");
    }
    /* The core now runs from HSI16: every timing is wrong. Reset; the clock init falls
     * back to the HSI PLL if the crystal does not restart. */
    NVIC_SystemReset();
}

void HardFault_Handler(void)
{
    TIM1->BDTR &= ~TIM_BDTR_MOE;
    note_set("hardfault");
    NVIC_SystemReset();
}

void MemManage_Handler(void) { HardFault_Handler(); }
void BusFault_Handler(void) { HardFault_Handler(); }
void UsageFault_Handler(void) { HardFault_Handler(); }

/* ---------------- slow checks ---------------- */
void protect_comm_feed(void) { s_last_rx_ms = sys_millis(); }
void protect_set_busy(bool b) { s_busy = b; if (!b) s_last_rx_ms = sys_millis(); }

static uint32_t last_rx_ms(void)
{
    /* any received byte counts (lines may sit unprocessed during a long output) */
    uint32_t u = uart_last_rx_ms();
    return (int32_t)(u - s_last_rx_ms) > 0 ? u : s_last_rx_ms;
}

void protect_poll(void)
{
    uint32_t now = sys_millis();
    bool running = (pwm_state() != PWM_IDLE);

    /* re-arm the break interrupt once the break input has gone away. A break flag seen here
     * while the bridge runs is a break the (masked) ISR never handled: treat it as one. */
    if (!(TIM1->DIER & TIM_DIER_BIE)) {
        uint32_t sr = TIM1->SR & (TIM_SR_BIF | TIM_SR_B2IF | TIM_SR_SBIF);
        if (sr && pwm_state() != PWM_IDLE) protect_trip(sr & TIM_SR_SBIF ? FAULT_SYSBRK : FAULT_BRK, 0x100u);
        TIM1->SR = ~(TIM_SR_BIF | TIM_SR_B2IF | TIM_SR_SBIF);
        __DSB();
        if (!(TIM1->SR & (TIM_SR_BIF | TIM_SR_B2IF | TIM_SR_SBIF))) TIM1->DIER |= TIM_DIER_BIE;
    }

    /* E-stop button, 20 ms debounce, works in any state */
    if (LL_GPIO_IsInputPinSet(PIN_BUTTON) == 0) {
        if (s_btn_ms == 0) s_btn_ms = now ? now : 1;
        else if (now - s_btn_ms >= 20u && running) protect_trip(FAULT_ESTOP, 0);
    } else {
        s_btn_ms = 0;
    }

    if (!running) return;

    float vbus = analog_vbus();
    if (!isnan(vbus)) {
        if (vbus < s_p.vbus_min) protect_trip(FAULT_UV, (uint32_t)(vbus * 1000.0f));
        if (vbus > s_p.vbus_max) protect_trip(FAULT_OV_SW, (uint32_t)(vbus * 1000.0f));
    }
    float tn = analog_t_ntc();
    if (isnan(tn)) protect_trip(FAULT_OT_NTC, 0xFFFFu);                  /* NTC open / shorted */
    else if (tn > s_p.temp_max) protect_trip(FAULT_OT_NTC, (uint32_t)(tn * 10.0f));
    float tm = analog_t_mcu();
    if (!isnan(tm) && tm > MCU_TEMP_MAX) protect_trip(FAULT_OT_MCU, (uint32_t)(tm * 10.0f));
    uint32_t rx = last_rx_ms();
    if (s_p.wdt_ms > 0 && !s_busy && (int32_t)(now - rx) > s_p.wdt_ms) protect_trip(FAULT_COMM, now - rx);
}

/* Slow fault conditions that are still present (used by clear) */
static uint32_t slow_active(void)
{
    uint32_t a = 0;
    float vbus = analog_vbus();
    if (!isnan(vbus) && vbus < s_p.vbus_min) a |= FAULT_UV;
    if (!isnan(vbus) && vbus > s_p.vbus_max) a |= FAULT_OV_SW;
    float tn = analog_t_ntc();
    if (isnan(tn) || tn > s_p.temp_max) a |= FAULT_OT_NTC;
    float tm = analog_t_mcu();
    if (!isnan(tm) && tm > MCU_TEMP_MAX) a |= FAULT_OT_MCU;
    return a;
}

int protect_check_start(const char **why)
{
    if (s_latched) { *why = "fault latched (use clear)"; return 7; }
    uint32_t a = protect_active();
    if (a & FAULT_ESTOP) { *why = "e-stop button pressed"; return 7; }
    if (a) { *why = "protection comparator active"; return 7; }
    float vbus = analog_vbus();
    if (isnan(vbus) || vbus < s_p.vbus_min) { *why = "vbus below vbus_min"; return 8; }
    if (vbus > s_p.vbus_max) { *why = "vbus above vbus_max"; return 8; }
    float tn = analog_t_ntc();
    if (isnan(tn)) { *why = "ntc sensor fault (open or shorted)"; return 8; }
    if (tn > s_p.temp_max) { *why = "ntc over temperature"; return 8; }
    float tm = analog_t_mcu();
    if (!isnan(tm) && tm > MCU_TEMP_MAX) { *why = "mcu over temperature"; return 8; }
    if (!analog_cal_valid()) { *why = "current-sense zero calibration failed (run cal)"; return 8; }
    return 0;
}

uint32_t protect_clear(void)
{
    uint32_t a = protect_active() | slow_active();
    uint32_t pm = irq_save();
    uint32_t keep = s_latched & a;
    s_latched = keep;
    irq_restore(pm);
    TIM1->SR = ~(TIM_SR_BIF | TIM_SR_B2IF | TIM_SR_SBIF);
    __DSB();
    if (!(TIM1->SR & (TIM_SR_BIF | TIM_SR_B2IF | TIM_SR_SBIF))) TIM1->DIER |= TIM_DIER_BIE;
    s_last_rx_ms = sys_millis();
    return keep;
}

uint32_t protect_take_new(void)
{
    uint32_t pm = irq_save();
    uint32_t n = s_new;
    s_new = 0;
    irq_restore(pm);
    return n;
}
