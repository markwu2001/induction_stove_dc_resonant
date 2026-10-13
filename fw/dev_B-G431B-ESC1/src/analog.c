/* analog.c - OPAMP + ADC configuration and scaling. See analog.h for the channel plan. */
#include "analog.h"
#include "sampler.h"
#include "sys.h"
#include <math.h>
#include "stm32g4xx_ll_bus.h"
#include "stm32g4xx_ll_gpio.h"
#include "stm32g4xx_ll_adc.h"
#include "stm32g4xx_ll_opamp.h"

const uint16_t g_ch_offset_counts[NCH] = {
    [CH_IA] = 0, [CH_IB] = 0, [CH_IC] = 100, [CH_VBUS] = 100,
    [CH_VA] = 248, [CH_VC] = 248, [CH_VB] = 396, [CH_NTC] = 396,
};

/* ADC channel numbers (raw) */
#define CH1_VOPAMP1 13u
#define CH1_VBUS     1u
#define CH1_BEMF3   14u
#define CH1_NTC      5u
#define CH1_POT     11u
#define CH1_VTS     16u
#define CH1_VREF    18u
#define CH2_VOPAMP2 16u
#define CH2_VOPAMP3 18u
#define CH2_BEMF1   17u
#define CH2_BEMF2    5u

/* SMP codes */
#define SMP_12C5   2u
#define SMP_24C5   3u
#define SMP_47C5   4u
#define SMP_247C5  6u

#define TS_CAL1    (*(const uint16_t *)0x1FFF75A8UL)   /* 30 degC @ 3.0 V */
#define TS_CAL2    (*(const uint16_t *)0x1FFF75CAUL)   /* 130 degC @ 3.0 V */
#define VREFINT_CAL (*(const uint16_t *)0x1FFF75AAUL)  /* @ 3.0 V */

static cal_t s_cal;            /* main-loop copy */
static float s_vbus_f = NAN;
static float s_ntc_f = NAN;
static float s_tmcu = NAN, s_vdda = NAN, s_pot = NAN;
static uint32_t s_last_seq;
static uint32_t s_ntc_bad;
static bool s_cal_valid;

/* ---------------- low level ---------------- */
static void set_smp(ADC_TypeDef *adc, uint32_t ch, uint32_t smp)
{
    if (ch < 10) adc->SMPR1 = (adc->SMPR1 & ~(7u << (3u * ch))) | (smp << (3u * ch));
    else adc->SMPR2 = (adc->SMPR2 & ~(7u << (3u * (ch - 10u)))) | (smp << (3u * (ch - 10u)));
}

static void adc_power_up_cal(ADC_TypeDef *adc)
{
    /* CR has 'rs' bits: never write 1 to them by accident (write only the bits we mean) */
    adc->CR = 0;                                 /* DEEPPWD = 0 */
    adc->CR = ADC_CR_ADVREGEN;
    sys_delay_us(25);                            /* tADCVREG_STUP = 20 us max */
    adc->CR = ADC_CR_ADVREGEN | ADC_CR_ADCAL;    /* single-ended calibration */
    while (adc->CR & ADC_CR_ADCAL) {}
    sys_delay_us(2);                             /* >= 4 ADC clocks before ADEN */
}

static void adc_enable(ADC_TypeDef *adc)
{
    adc->ISR = ADC_ISR_ADRDY;
    do {
        adc->CR = ADC_CR_ADVREGEN | ADC_CR_ADEN;
    } while (!(adc->ISR & ADC_ISR_ADRDY));
    adc->ISR = ADC_ISR_ADRDY;
}

static inline uint32_t jsqr(uint32_t c1, uint32_t c2, uint32_t c3, uint32_t c4, uint32_t extsel, uint32_t exten)
{
    return (3u << ADC_JSQR_JL_Pos) | (extsel << ADC_JSQR_JEXTSEL_Pos) | (exten << ADC_JSQR_JEXTEN_Pos) |
           (c1 << ADC_JSQR_JSQ1_Pos) | (c2 << ADC_JSQR_JSQ2_Pos) | (c3 << ADC_JSQR_JSQ3_Pos) |
           (c4 << ADC_JSQR_JSQ4_Pos);
}

static void opamp_init(OPAMP_TypeDef *op)
{
    /* PGA, non-inverting gain 16 with the network bottom on VINM0 (= shunt Kelvin ground),
     * VINP0, high-speed, output routed internally to the ADC, factory trim:
     * PGA_GAIN = 01011, VM_SEL = 10, OPAHSM = 1, OPAINTOEN = 1 -> 0x0002C1C0 (+ trim bits). */
    uint32_t v = op->CSR & (OPAMP_CSR_TRIMOFFSETN | OPAMP_CSR_TRIMOFFSETP);
    v |= (0x0Bu << OPAMP_CSR_PGGAIN_Pos) | OPAMP_CSR_VMSEL_1 | OPAMP_CSR_HIGHSPEEDEN | OPAMP_CSR_OPAMPINTEN;
    op->CSR = v;
    op->CSR = v | OPAMP_CSR_OPAMPxEN;
}

void analog_init(void)
{
    LL_APB2_GRP1_EnableClock(LL_APB2_GRP1_PERIPH_SYSCFG);
    LL_AHB2_GRP1_EnableClock(LL_AHB2_GRP1_PERIPH_ADC12 | LL_AHB2_GRP1_PERIPH_GPIOA |
                             LL_AHB2_GRP1_PERIPH_GPIOB | LL_AHB2_GRP1_PERIPH_GPIOC);

    /* Analog pins stay in their reset (analog) mode; make that explicit. The OPAMP VINM0 pins
     * (PA3/PA5/PB2) must never toggle digitally (ES0431 2.7.1). */
    LL_GPIO_SetPinMode(GPIOA, LL_GPIO_PIN_0 | LL_GPIO_PIN_1 | LL_GPIO_PIN_2 | LL_GPIO_PIN_3 |
                       LL_GPIO_PIN_4 | LL_GPIO_PIN_5 | LL_GPIO_PIN_6 | LL_GPIO_PIN_7, LL_GPIO_MODE_ANALOG);
    LL_GPIO_SetPinMode(GPIOB, LL_GPIO_PIN_0 | LL_GPIO_PIN_1 | LL_GPIO_PIN_2 | LL_GPIO_PIN_11 |
                       LL_GPIO_PIN_12 | LL_GPIO_PIN_14, LL_GPIO_MODE_ANALOG);
    LL_GPIO_SetPinMode(GPIOC, LL_GPIO_PIN_4, LL_GPIO_MODE_ANALOG);

    /* BEMF dividers on: GPIO_BEMF (PB5) driven low */
    LL_GPIO_ResetOutputPin(PIN_GPIO_BEMF);
    LL_GPIO_SetPinOutputType(PIN_GPIO_BEMF, LL_GPIO_OUTPUT_PUSHPULL);
    LL_GPIO_SetPinMode(PIN_GPIO_BEMF, LL_GPIO_MODE_OUTPUT);

    opamp_init(OPAMP1);
    opamp_init(OPAMP2);
    opamp_init(OPAMP3);
    sys_delay_us(10);                            /* tWAKEUP 6 us max */

    /* ADC12 common: sync HCLK/4, VREFINT + temperature sensor, dual injected simultaneous.
     * Must be written while both ADCs are disabled. */
    ADC12_COMMON->CCR = (3u << ADC_CCR_CKMODE_Pos) | ADC_CCR_VREFEN | ADC_CCR_VSENSESEL |
                        (5u << ADC_CCR_DUAL_Pos);

    adc_power_up_cal(ADC1);
    adc_power_up_cal(ADC2);

    /* CFGR: 12-bit, right aligned, injected queue disabled (JQDIS = 1, reset value),
     * regular group software-triggered single conversions, overrun -> overwrite. */
    ADC1->CFGR = ADC_CFGR_JQDIS | ADC_CFGR_OVRMOD;
    ADC2->CFGR = ADC_CFGR_JQDIS | ADC_CFGR_OVRMOD;
    ADC1->CFGR2 = 0;
    ADC2->CFGR2 = 0;

    set_smp(ADC1, CH1_VOPAMP1, SMP_12C5);
    set_smp(ADC1, CH1_VBUS, SMP_12C5);
    set_smp(ADC1, CH1_BEMF3, SMP_24C5);
    set_smp(ADC1, CH1_NTC, SMP_24C5);
    set_smp(ADC1, CH1_POT, SMP_47C5);
    set_smp(ADC1, CH1_VTS, SMP_247C5);
    set_smp(ADC1, CH1_VREF, SMP_247C5);
    set_smp(ADC2, CH2_VOPAMP2, SMP_12C5);
    set_smp(ADC2, CH2_VOPAMP3, SMP_12C5);
    set_smp(ADC2, CH2_BEMF1, SMP_24C5);
    set_smp(ADC2, CH2_BEMF2, SMP_24C5);

    /* Injected: trigger TIM8_TRGO2 (JEXTSEL 01010) on both edges (TIM8 CH4 toggles on match). In dual mode the slave's
     * trigger fields are ignored, but its sequence must be programmed. */
    ADC1->JSQR = jsqr(CH1_VOPAMP1, CH1_VBUS, CH1_BEMF3, CH1_NTC, 10u, 3u);
    ADC2->JSQR = jsqr(CH2_VOPAMP2, CH2_VOPAMP3, CH2_BEMF1, CH2_BEMF2, 10u, 3u);

    /* Regular: one channel per software start, set in analog_poll() */
    ADC1->SQR1 = (0u << ADC_SQR1_L_Pos) | (CH1_VREF << ADC_SQR1_SQ1_Pos);

    adc_enable(ADC1);
    adc_enable(ADC2);

    /* Equal-length sequences: the master's JEOS means both are done */
    ADC1->ISR = ADC_ISR_JEOS | ADC_ISR_JEOC | ADC_ISR_EOC | ADC_ISR_EOS | ADC_ISR_OVR;
    ADC2->ISR = ADC_ISR_JEOS | ADC_ISR_JEOC | ADC_ISR_EOC | ADC_ISR_EOS | ADC_ISR_OVR;
    ADC1->IER = ADC_IER_JEOSIE;
    NVIC_SetPriority(ADC1_2_IRQn, 1);
    NVIC_EnableIRQ(ADC1_2_IRQn);

    /* Arm injected conversions (master JADSTART also arms the slave) */
    ADC1->CR = ADC_CR_ADVREGEN | ADC_CR_JADSTART;

    cfg_t tmp;
    cfg_defaults(&tmp);
    s_cal = tmp.cal;
}

/* ---------------- scaling ---------------- */
float analog_leg_current(int leg, uint16_t raw)
{
    return (s_cal.i_zero[leg] - raw_to_v(raw)) * s_cal.i_gain[leg];
}

float analog_vbus_from_raw(uint16_t raw) { return raw_to_v(raw) * s_cal.vbus_gain; }

float analog_vph_from_raw(uint16_t raw)
{
    float v = s_cal.vph_gain * (raw_to_v(raw) - s_cal.vph_off);
    return v < 0.0f ? 0.0f : v;
}

float analog_ntc_from_raw(uint16_t raw)
{
    float v = raw_to_v(raw);
    if (v < 0.01f || v > ADC_VREF_V - 0.01f) return NAN;
    float r = NTC_R_PULLDOWN * (ADC_VREF_V / v - 1.0f);         /* NTC resistance */
    float inv_t = 1.0f / 298.15f + logf(r / NTC_R25) / s_cal.ntc_beta;
    return 1.0f / inv_t - 273.15f;
}

void analog_apply_cal(const cal_t *c)
{
    s_cal = *c;
    sampler_apply_cal(c);
}

/* ---------------- slow channels ---------------- */
static int s_reg_idx;
static uint32_t s_reg_t0;
static bool s_reg_busy;
static uint32_t s_last_reg_ms;

void analog_poll(void)
{
    uint32_t now = sys_millis();

    /* Filter VBUS and NTC from the latest injected samples */
    sampler_latest_t l;
    sampler_get_latest(&l);
    if (l.seq != s_last_seq) {
        s_last_seq = l.seq;
        float vb = analog_vbus_from_raw(l.raw[CH_VBUS]);
        float tn = analog_ntc_from_raw(l.raw[CH_NTC]);
        s_vbus_f = isnan(s_vbus_f) ? vb : s_vbus_f + 0.05f * (vb - s_vbus_f);
        if (!isnan(tn)) {
            s_ntc_bad = 0;
            s_ntc_f = isnan(s_ntc_f) ? tn : s_ntc_f + 0.02f * (tn - s_ntc_f);
        } else if (++s_ntc_bad > 20u) {
            s_ntc_f = NAN;              /* open or shorted NTC: reported as a sensor fault */
        }
    }

    /* One regular conversion every 10 ms, rotating VREFINT -> VTS -> POT */
    if (s_reg_busy) {
        if (ADC1->ISR & ADC_ISR_EOC) {
            uint16_t d = (uint16_t)ADC1->DR;
            s_reg_busy = false;
            switch (s_reg_idx) {
            case 0:
                if (d) s_vdda = 3.0f * (float)VREFINT_CAL / (float)d;
                break;
            case 1: {
                float vref = isnan(s_vdda) ? ADC_VREF_V : s_vdda;
                float ts = (float)d * vref / 3.0f;
                s_tmcu = 30.0f + (ts - (float)TS_CAL1) * (100.0f / (float)(TS_CAL2 - TS_CAL1));
                break;
            }
            default:
                s_pot = (float)d / ADC_FULL_SCALE;
                break;
            }
            s_reg_idx = (s_reg_idx + 1) % 3;
        } else if (now - s_reg_t0 > 50u) {
            /* starved by injected conversions: abort and try again later. ADSTP may only be
             * set while ADSTART = 1 (RM0440 ADC_CR); bounded wait for the stop. */
            if (ADC1->CR & ADC_CR_ADSTART) {
                ADC1->CR = ADC_CR_ADVREGEN | ADC_CR_ADSTP;
                for (uint32_t i = 0; i < 100000u && (ADC1->CR & ADC_CR_ADSTART); i++) {}
            }
            if (!(ADC1->ISR & ADC_ISR_EOC)) s_reg_busy = false;   /* else: read it next pass */
        }
    } else if (now - s_last_reg_ms >= 10u) {
        static const uint32_t chs[3] = { CH1_VREF, CH1_VTS, CH1_POT };
        s_last_reg_ms = now;
        ADC1->SQR1 = (0u << ADC_SQR1_L_Pos) | (chs[s_reg_idx] << ADC_SQR1_SQ1_Pos);
        ADC1->ISR = ADC_ISR_EOC | ADC_ISR_EOS | ADC_ISR_OVR;
        sampler_request_gap();          /* give the 6 us conversion a window between triggers */
        ADC1->CR = ADC_CR_ADVREGEN | ADC_CR_ADSTART;
        s_reg_busy = true;
        s_reg_t0 = now;
    }
}

float analog_vbus(void) { return s_vbus_f; }
float analog_t_ntc(void) { return s_ntc_f; }
float analog_t_mcu(void) { return s_tmcu; }
float analog_vdda(void) { return s_vdda; }
float analog_pot(void) { return s_pot; }

bool analog_calibrate_offsets(void)
{
    float sum[NUM_LEGS] = { 0 };
    int n = 0;
    uint32_t seq = 0, t0 = sys_millis();
    while (n < 256 && sys_millis() - t0 < 1000u) {
        sampler_latest_t l;
        sampler_get_latest(&l);
        if (l.seq != seq) {
            seq = l.seq;
            for (int x = 0; x < NUM_LEGS; x++) sum[x] += raw_to_v(l.raw[g_leg_ich[x]]);
            n++;
        }
        sys_wdg_kick();
    }
    if (n < 32) return false;
    cal_t c = s_cal;
    for (int x = 0; x < NUM_LEGS; x++) {
        float z = sum[x] / (float)n;
        /* nominal ~2.06 V; reject anything far off (wiring/OPAMP problem or current flowing) */
        if (fabsf(z - CS_ZERO_V_NOMINAL) > 0.25f) return false;
        c.i_zero[x] = z;
    }
    g_cfg.cal = c;
    analog_apply_cal(&c);
    s_cal_valid = true;
    return true;
}

bool analog_cal_valid(void) { return s_cal_valid; }
