/*
 * board.h - B-G431B-ESC1 (MB1419 rev C-01) hardware description.
 *
 * Sources: UM2516 rev 4 (pinout table 4), MB1419 C-01 schematic (sheets 3-6),
 * SimpleFOC B-G431B-ESC1 HAL (OPAMP PGA config), L6387E and STL180N6F7 datasheets.
 *
 * Power stage: 3 half-bridges (STL180N6F7, 60 V) driven by L6387ED
 * (HIN = TIM1_CHx, LIN = TIM1_CHxN, both active high, internal pull-downs,
 * interlocked but NO internal deadtime -> deadtime comes from TIM1 only).
 * Gate driver supply +10 V comes from an L7986 buck fed from VBUS, so the
 * gate drivers are dead when only USB powers the board.
 *
 * Leg numbering used everywhere in this firmware:
 *   leg A = leg 0 = TIM1 CH1/CH1N = OUT1 = shunt R54 = OPAMP1 = BEMF1
 *   leg B = leg 1 = TIM1 CH2/CH2N = OUT2 = shunt R55 = OPAMP2 = BEMF2
 *   leg C = leg 2 = TIM1 CH3/CH3N = OUT3 = shunt R56 = OPAMP3 = BEMF3
 */
#ifndef BOARD_H
#define BOARD_H

#define NUM_LEGS 3

/* ---------------- Clocks ---------------- */
#define BOARD_HSE_HZ        8000000u
#define SYSCLK_HZ           170000000u
#define TIM_CLK_HZ          170000000u   /* TIM1/TIM8 kernel clock (APB2 x1) */

/* ---------------- Pins ---------------- */
/* TIM1 outputs (AF6 on PA8/9/10/12, AF4 on PC13/PB15 - see pwm.c) */
#define PIN_TIM1_CH1   GPIOA, LL_GPIO_PIN_8
#define PIN_TIM1_CH2   GPIOA, LL_GPIO_PIN_9
#define PIN_TIM1_CH3   GPIOA, LL_GPIO_PIN_10
#define PIN_TIM1_CH1N  GPIOC, LL_GPIO_PIN_13
#define PIN_TIM1_CH2N  GPIOA, LL_GPIO_PIN_12
#define PIN_TIM1_CH3N  GPIOB, LL_GPIO_PIN_15

/* Red status LED, active high (R28 510R) */
#define PIN_LED        GPIOC, LL_GPIO_PIN_6
/* User button on daughterboard, 10k pull-up, pressed = low */
#define PIN_BUTTON     GPIOC, LL_GPIO_PIN_10
/* BEMF divider enable: drive LOW to connect the 2.2k bottom resistors */
#define PIN_GPIO_BEMF  GPIOB, LL_GPIO_PIN_5
/* J3 pin 4 "PWM" input pad, 5 V tolerant. Used here as scope sync output. */
#define PIN_SYNC_OUT   GPIOA, LL_GPIO_PIN_15
/* CAN transceiver shutdown / termination (unused, left as reset default) */
#define PIN_CAN_SHDN   GPIOC, LL_GPIO_PIN_11
#define PIN_CAN_TERM   GPIOC, LL_GPIO_PIN_14

/* USART2 <-> ST-LINK/V2-1 virtual COM port (AF7) */
#define PIN_UART_TX    GPIOB, LL_GPIO_PIN_3
#define PIN_UART_RX    GPIOB, LL_GPIO_PIN_4

/* Analog pins */
#define PIN_VBUS       GPIOA, LL_GPIO_PIN_0   /* ADC12_IN1, COMP3_INP */
#define PIN_OPA1_VINP  GPIOA, LL_GPIO_PIN_1   /* COMP1_INP */
#define PIN_OPA1_VOUT  GPIOA, LL_GPIO_PIN_2   /* not connected on PCB */
#define PIN_OPA1_VINM  GPIOA, LL_GPIO_PIN_3
#define PIN_BEMF1      GPIOA, LL_GPIO_PIN_4   /* ADC2_IN17 */
#define PIN_OPA2_VINM  GPIOA, LL_GPIO_PIN_5
#define PIN_OPA2_VOUT  GPIOA, LL_GPIO_PIN_6   /* not connected on PCB */
#define PIN_OPA2_VINP  GPIOA, LL_GPIO_PIN_7   /* COMP2_INP */
#define PIN_BEMF2      GPIOC, LL_GPIO_PIN_4   /* ADC2_IN5 */
#define PIN_OPA3_VINP  GPIOB, LL_GPIO_PIN_0   /* COMP4_INP */
#define PIN_OPA3_VOUT  GPIOB, LL_GPIO_PIN_1   /* TP3 only */
#define PIN_OPA3_VINM  GPIOB, LL_GPIO_PIN_2
#define PIN_BEMF3      GPIOB, LL_GPIO_PIN_11  /* ADC12_IN14 */
#define PIN_POT        GPIOB, LL_GPIO_PIN_12  /* ADC1_IN11, daughterboard pot */
#define PIN_NTC        GPIOB, LL_GPIO_PIN_14  /* ADC1_IN5 */

/* ---------------- Analog scaling (nominal; see analog.c for calibration) ---- */
#define ADC_VREF_V          3.3f      /* VREF+ = VDDA = 3.3 V on this board */
#define ADC_FULL_SCALE      4095.0f

/* Current sense chain (per leg, identical):
 *   shunt Rs = 3 mOhm between low-side FET source and GND
 *   front end: node = Vsh * K_DIV + V_BIAS   (1.5k from shunt, 22k to 3V3, 2.2k to GND)
 *     K_DIV  = (1/1.5k) / (1/22k + 1/2.2k + 1/1.5k) = 0.571429
 *     V_BIAS = 3.3 * (1/22k) / (same sum)          = 0.128571 V
 *   OPAMP PGA x16 referenced to the shunt ground (VINM0) -> Vout = 16 * node
 *   => 9.142857 V/V on the shunt, 27.43 mV/A, ~2.06 V output at 0 A.
 * Vsh > 0 when current flows DOWN through the low-side FET into the shunt,
 * i.e. current flowing from the load INTO the switch node. We report leg
 * current as positive OUT of the switch node into the load, so
 *   i_leg = -(Vout - Vout0) / (16 * K_DIV * Rs).
 * The shunt only carries current while the low-side FET (or its body diode)
 * conducts. Measurable range at the ADC: about -40 A .. +70 A (i_leg). */
#define SHUNT_OHM           0.003f
#define CS_K_DIV            0.5714286f
#define CS_V_BIAS           0.1285714f
#define CS_PGA_GAIN         16.0f
#define CS_V_PER_A          (CS_PGA_GAIN * CS_K_DIV * SHUNT_OHM)   /* 0.027429 V/A */

/* VBUS divider: 169k / 18k -> 0.0962567, full scale 34.3 V (D16 clamp) */
#define VBUS_DIV            (18.0f / (169.0f + 18.0f))

/* BEMF / phase-voltage divider, active only while GPIO_BEMF is low:
 *   OUTx -10k- node -2.2k- BAT30 diode -> GPIO_BEMF (0 V), node clamped to 3V3.
 *   Vnode ~= Vout * 2.2/12.2 + Vd * 10/12.2 for Vout > Vd.
 *   Saturates (D10 clamp) above roughly 17 V on the switch node. */
#define VPH_DIV             (2.2f / 12.2f)
#define VPH_DIODE_V         0.20f

/* NTC: 3V3 - RT1 (10k NTC) - node - 4.7k - GND; beta assumed 3380 K (tunable) */
#define NTC_R_PULLDOWN      4700.0f
#define NTC_R25             10000.0f
#define NTC_BETA_DEFAULT    3380.0f

#endif /* BOARD_H */
