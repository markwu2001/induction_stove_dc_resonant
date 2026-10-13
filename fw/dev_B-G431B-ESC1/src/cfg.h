/* cfg.h - user configuration (everything exposed as a parameter) and shared types.
 *
 * Ownership: g_cfg is written only from the main loop (params.c / control.c).
 * Interrupt code never reads g_cfg directly; each module receives a copy through
 * its *_apply() function, which publishes it to ISR context atomically. */
#ifndef CFG_H
#define CFG_H

#include <stdint.h>
#include <stdbool.h>
#include "board.h"

#define FW_NAME     "esc-tank"
#define FW_VERSION  "0.1.0"

/* ---------------- Modulator ---------------- */
typedef enum { MOD_PHASE = 0, MOD_DUTY = 1 } mod_mode_t;
typedef enum { LEG_OFF = 0, LEG_PWM = 1, LEG_LOW = 2 } leg_mode_t;

#define FREQ_MIN_HZ     3000.0f
#define FREQ_MAX_HZ     150000.0f   /* keeps the per-period ISRs well inside a period */
#define DT_MAX_NS       5900.0f
#define PH_LIMIT_DEG    90.0f
#define DUTY_MAX        0.98f

typedef struct {
    int32_t mode;            /* mod_mode_t */
    float freq;              /* Hz setpoint */
    float freq_slew;         /* Hz/ms, 0 = instant */
    float fstart;            /* Hz, 0 = no soft start */
    float start_slew;        /* Hz/ms used during soft start */
    float dt_hs;             /* ns, before high-side turn-on (DTG) */
    float dt_ls;             /* ns, before low-side turn-on (DTGF) */
    int32_t leg[NUM_LEGS];   /* leg_mode_t */
    int32_t inv[NUM_LEGS];   /* 0/1 */
    float ph[NUM_LEGS];      /* deg, phase mode */
    float ps_ab;             /* deg, convenience (writes ph[0], ph[1]) */
    float ph_slew;           /* deg/ms */
    float duty[NUM_LEGS];    /* 0..DUTY_MAX, duty mode */
    float precharge_us;
    float dt_min;            /* ns, floor for dt_hs/dt_ls (shoot-through guard) */
} pwm_cfg_t;

/* ---------------- Protection ---------------- */
typedef struct {
    float ocp_hw;       /* A */
    float ovp_hw;       /* V */
    float ocp_sw;       /* A */
    float vbus_min;     /* V */
    float vbus_max;     /* V */
    float temp_max;     /* degC */
    int32_t wdt_ms;     /* 0 = off */
} prot_cfg_t;

/* ---------------- Sampler / measurement ---------------- */
#define SAMP_N_MAX 200
typedef struct {
    int32_t n;          /* points per sweep */
    float start_deg;
    float span_deg;
    int32_t settle;     /* periods */
    float i_blank_ns;
    int32_t itank[NUM_LEGS];  /* -1, 0, +1 */
    int32_t ref_leg;
    float adc_lat_ns;   /* trigger -> first-rank sampling instant */
} samp_cfg_t;

/* ---------------- Control ---------------- */
typedef enum { CTRL_OFF = 0, CTRL_PI = 1 } ctrl_mode_t;
typedef enum { CM_I1 = 0, CM_IRMS, CM_LAG, CM_ICOMM, CM_POWER } ctrl_meas_t;
typedef enum { CA_FREQ = 0, CA_PS_AB, CA_DUTY_A } ctrl_act_t;
typedef struct {
    int32_t mode;
    int32_t meas;
    int32_t act;
    float sp;
    float kp;
    float ki;
    float out_min;
    float out_max;
    float slew;         /* actuator units per second, 0 = none */
    float zvs_lag_min;  /* deg */
} ctrl_cfg_t;

/* ---------------- Calibration ---------------- */
typedef struct {
    float i_gain[NUM_LEGS];   /* A per volt at OPAMP output */
    float i_zero[NUM_LEGS];   /* V at OPAMP output for 0 A (measured by cal) */
    float vbus_gain;          /* V per V at PA0 */
    float vph_gain;           /* V per V at BEMF pin */
    float vph_off;            /* V at BEMF pin for 0 V switch node */
    float ntc_beta;
} cal_t;

typedef struct {
    pwm_cfg_t pwm;
    prot_cfg_t prot;
    samp_cfg_t samp;
    ctrl_cfg_t ctrl;
    cal_t cal;
} cfg_t;

extern cfg_t g_cfg;
void cfg_defaults(cfg_t *c);

/* ---------------- Faults ---------------- */
enum {
    FAULT_OCP_HW   = 1u << 0,   /* COMP1/2/4 -> TIM1 break */
    FAULT_OVP_HW   = 1u << 1,   /* COMP3 -> TIM1 break */
    FAULT_BRK      = 1u << 2,   /* break with no comparator active (spike / unknown) */
    FAULT_OCP_SW   = 1u << 3,
    FAULT_UV       = 1u << 4,
    FAULT_OV_SW    = 1u << 5,
    FAULT_OT_NTC   = 1u << 6,
    FAULT_OT_MCU   = 1u << 7,
    FAULT_COMM     = 1u << 8,
    FAULT_CLOCK    = 1u << 9,   /* HSE clock security system */
    FAULT_SYSBRK   = 1u << 10,  /* TIM1 system break (lockup, ECC, ...) */
    FAULT_ESTOP    = 1u << 11,  /* daughterboard button */
    FAULT_INTERNAL = 1u << 12,  /* timing / sanity check failed */
};
#define FAULT_COUNT 13

/* ---------------- Shared timing snapshot (modulator -> sampler) ----------------
 * Positions are timer counts (170 MHz) measured from the start of the current
 * switching period (the TIM1 update event that also resets TIM8). */
typedef struct {
    uint32_t period;              /* T in counts */
    uint32_t t_ref;               /* phase reference (0 deg) in counts from period start */
    uint32_t rise[NUM_LEGS];      /* OCxREF rising edge (high-side off->on request) */
    uint32_t fall[NUM_LEGS];      /* OCxREF falling edge */
    uint8_t  mode[NUM_LEGS];      /* leg_mode_t actually applied */
    uint16_t dt_hs;               /* applied deadtimes in counts */
    uint16_t dt_ls;
    uint32_t gen;                 /* increments whenever any of the above changes */
} pwm_timing_t;

#endif
