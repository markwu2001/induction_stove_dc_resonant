/* sys.c - clocks, time base, watchdog */
#include "sys.h"
#include "board.h"
#include "stm32g4xx_ll_bus.h"
#include "stm32g4xx_ll_rcc.h"
#include "stm32g4xx_ll_pwr.h"
#include "stm32g4xx_ll_system.h"
#include "stm32g4xx_ll_utils.h"

static volatile uint32_t s_ms;
static bool s_hse;
static uint32_t s_reset_flags;

void SysTick_Handler(void) { s_ms++; }

uint32_t sys_millis(void) { return s_ms; }
bool sys_using_hse(void) { return s_hse; }

static bool wait_flag(volatile uint32_t *reg, uint32_t mask, uint32_t want, uint32_t spins)
{
    while (spins--) {
        if ((*reg & mask) == want) return true;
    }
    return false;
}

bool sys_clock_init(void)
{
    s_reset_flags = RCC->CSR;
    RCC->CSR |= RCC_CSR_RMVF;

    LL_APB2_GRP1_EnableClock(LL_APB2_GRP1_PERIPH_SYSCFG);
    LL_APB1_GRP1_EnableClock(LL_APB1_GRP1_PERIPH_PWR);

    /* Flash: 4 wait states for 170 MHz in range 1 boost mode; caches + prefetch */
    LL_FLASH_SetLatency(LL_FLASH_LATENCY_4);
    while (LL_FLASH_GetLatency() != LL_FLASH_LATENCY_4) {}
    FLASH->ACR |= FLASH_ACR_PRFTEN | FLASH_ACR_ICEN | FLASH_ACR_DCEN;

    /* Range 1 boost mode (R1MODE = 0) is required above 150 MHz */
    LL_PWR_SetRegulVoltageScaling(LL_PWR_REGU_VOLTAGE_SCALE1);
    LL_PWR_EnableRange1BoostMode();

    /* Try the 8 MHz HSE crystal first */
    LL_RCC_HSE_Enable();
    s_hse = wait_flag(&RCC->CR, RCC_CR_HSERDY, RCC_CR_HSERDY, 2000000u);

    LL_RCC_PLL_Disable();
    while (LL_RCC_PLL_IsReady()) {}
    if (s_hse) {
        /* 8 MHz / 2 = 4 MHz -> x85 = 340 MHz VCO -> /2 = 170 MHz */
        LL_RCC_PLL_ConfigDomain_SYS(LL_RCC_PLLSOURCE_HSE, LL_RCC_PLLM_DIV_2, 85, LL_RCC_PLLR_DIV_2);
    } else {
        LL_RCC_HSE_Disable();
        /* 16 MHz / 4 = 4 MHz -> x85 = 340 MHz -> /2 = 170 MHz */
        LL_RCC_PLL_ConfigDomain_SYS(LL_RCC_PLLSOURCE_HSI, LL_RCC_PLLM_DIV_4, 85, LL_RCC_PLLR_DIV_2);
    }
    LL_RCC_PLL_EnableDomain_SYS();
    LL_RCC_PLL_Enable();
    while (!LL_RCC_PLL_IsReady()) {}

    /* Switch through AHB/2 for at least 1 us when going above 80 MHz (RM0440 RCC) */
    LL_RCC_SetAHBPrescaler(LL_RCC_SYSCLK_DIV_2);
    LL_RCC_SetSysClkSource(LL_RCC_SYS_CLKSOURCE_PLL);
    while (LL_RCC_GetSysClkSource() != LL_RCC_SYS_CLKSOURCE_STATUS_PLL) {}
    for (volatile int i = 0; i < 200; i++) {}   /* >1 us at 85 MHz */
    LL_RCC_SetAHBPrescaler(LL_RCC_SYSCLK_DIV_1);
    LL_RCC_SetAPB1Prescaler(LL_RCC_APB1_DIV_1);
    LL_RCC_SetAPB2Prescaler(LL_RCC_APB2_DIV_1);

    SystemCoreClock = SYSCLK_HZ;

    if (s_hse) {
        LL_RCC_HSE_EnableCSS();   /* HSE failure -> NMI (handled in protect.c) */
    }

    /* DWT cycle counter */
    CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
    DWT->CYCCNT = 0;
    DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;

    /* 1 kHz SysTick, low priority */
    SysTick_Config(SYSCLK_HZ / 1000u);
    NVIC_SetPriority(SysTick_IRQn, 6);
    return s_hse;
}

void sys_delay_us(uint32_t us)
{
    uint32_t start = DWT->CYCCNT;
    uint32_t ticks = us * (SYSCLK_HZ / 1000000u);
    while ((DWT->CYCCNT - start) < ticks) {}
}

void sys_delay_ms(uint32_t ms)
{
    while (ms--) {
        sys_delay_us(1000);
        sys_wdg_kick();   /* harmless if the IWDG is not started */
    }
}

void sys_wdg_init(uint32_t timeout_ms)
{
    /* LSI ~32 kHz, prescaler /32 -> 1 kHz tick -> reload = timeout_ms */
    if (timeout_ms < 2) timeout_ms = 2;
    if (timeout_ms > 4095) timeout_ms = 4095;
    IWDG->KR = 0xCCCCu;            /* start (also starts LSI) */
    IWDG->KR = 0x5555u;            /* unlock PR/RLR */
    IWDG->PR = 3;                  /* /32 */
    IWDG->RLR = timeout_ms;
    while (IWDG->SR != 0) {}
    IWDG->KR = 0xAAAAu;
    /* Freeze the watchdog while the core is halted by the debugger */
    DBGMCU->APB1FZR1 |= DBGMCU_APB1FZR1_DBG_IWDG_STOP;
}

uint32_t sys_reset_flags(void) { return s_reset_flags; }

uint32_t sys_stack_free(void)
{
    extern uint32_t _sstack, _estack;
    const uint32_t *p = &_sstack;
    while (p < &_estack && *p == 0xA5A5A5A5u) p++;
    return (uint32_t)((uintptr_t)p - (uintptr_t)&_sstack);
}

const char *sys_reset_cause_str(void)
{
    uint32_t f = s_reset_flags;
    if (f & RCC_CSR_IWDGRSTF) return "iwdg";
    if (f & RCC_CSR_WWDGRSTF) return "wwdg";
    if (f & RCC_CSR_SFTRSTF)  return "software";
    if (f & RCC_CSR_BORRSTF)  return "brownout/por";
    if (f & RCC_CSR_PINRSTF)  return "pin";
    if (f & RCC_CSR_LPWRRSTF) return "lowpower";
    if (f & RCC_CSR_OBLRSTF)  return "optionbyte";
    return "unknown";
}

void sys_uid(uint32_t out[3])
{
    const uint32_t *uid = (const uint32_t *)UID_BASE;
    out[0] = uid[0];
    out[1] = uid[1];
    out[2] = uid[2];
}
