/* uart.c - USART2 on PB3 (TX) / PB4 (RX), AF7, kernel clock PCLK1 = 170 MHz.
 * TX: ring buffer drained by DMA1 channel 1 (DMAMUX request USART2_TX).
 * RX: RXNE interrupt into a ring buffer. */
#include "uart.h"
#include "board.h"
#include "sys.h"
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include "stm32g4xx_ll_bus.h"
#include "stm32g4xx_ll_gpio.h"
#include "stm32g4xx_ll_dma.h"
#include "stm32g4xx_ll_dmamux.h"
#include "stm32g4xx_ll_usart.h"

#define TX_SIZE 4096u   /* power of two */
#define RX_SIZE 1024u   /* power of two */

static uint8_t tx_buf[TX_SIZE];
static volatile uint32_t tx_head;      /* written by thread */
static volatile uint32_t tx_tail;      /* advanced by DMA ISR */
static volatile uint32_t tx_inflight;  /* bytes in the running DMA transfer */

static uint8_t rx_buf[RX_SIZE];
static volatile uint32_t rx_head;      /* written by ISR */
static volatile uint32_t rx_tail;      /* read by thread */
static volatile uint32_t rx_overruns;
static volatile uint32_t rx_last_ms;
static volatile bool rx_lost;
static void (*s_idle_hook)(void);

#define TX_DMA      DMA1
#define TX_DMA_CH   LL_DMA_CHANNEL_1

/* Start a DMA transfer of the contiguous chunk at the tail, if idle. Call with IRQs masked. */
static void tx_kick_locked(void)
{
    if (tx_inflight) return;
    uint32_t head = tx_head, tail = tx_tail;
    if (head == tail) return;
    uint32_t start = tail & (TX_SIZE - 1);
    uint32_t avail = head - tail;
    uint32_t chunk = TX_SIZE - start;
    if (chunk > avail) chunk = avail;
    tx_inflight = chunk;
    LL_DMA_DisableChannel(TX_DMA, TX_DMA_CH);
    LL_DMA_SetMemoryAddress(TX_DMA, TX_DMA_CH, (uint32_t)&tx_buf[start]);
    LL_DMA_SetDataLength(TX_DMA, TX_DMA_CH, chunk);
    LL_DMA_ClearFlag_GI1(TX_DMA);
    LL_DMA_EnableChannel(TX_DMA, TX_DMA_CH);
}

void DMA1_Channel1_IRQHandler(void)
{
    /* ES0431 2.3.1: never clear the global GIF flag of an enabled channel;
     * clear TC/HT/TE individually. */
    uint32_t done = LL_DMA_IsActiveFlag_TC1(TX_DMA) | LL_DMA_IsActiveFlag_TE1(TX_DMA);
    LL_DMA_ClearFlag_TC1(TX_DMA);
    LL_DMA_ClearFlag_HT1(TX_DMA);
    LL_DMA_ClearFlag_TE1(TX_DMA);
    if (done) {   /* on a transfer error the chunk is dropped rather than stalling TX */
        tx_tail += tx_inflight;
        tx_inflight = 0;
        tx_kick_locked();
    }
}

static inline void rx_push(uint8_t c)
{
    uint32_t h = rx_head;
    if ((h - rx_tail) < RX_SIZE) {
        rx_buf[h & (RX_SIZE - 1)] = c;
        rx_head = h + 1;
    } else {
        rx_overruns++;
        rx_lost = true;                  /* ring full: the current line is incomplete */
    }
}

void USART2_IRQHandler(void)
{
    /* FE/NE/PE describe the byte currently at the head of the RX FIFO: check them before
     * each read so the error marker (byte 0) lands right before the damaged byte. */
    for (;;) {
        uint32_t isr = USART2->ISR;
        if (isr & (USART_ISR_FE | USART_ISR_NE | USART_ISR_PE)) {
            USART2->ICR = USART_ICR_FECF | USART_ICR_NECF | USART_ICR_PECF;
            rx_overruns++;
            rx_push(0);
        }
        if (!(isr & USART_ISR_RXNE_RXFNE)) break;
        uint8_t c = (uint8_t)USART2->RDR;
        rx_last_ms = sys_millis();
        rx_push(c);
    }
    if (USART2->ISR & USART_ISR_ORE) {   /* bytes were lost before this point */
        USART2->ICR = USART_ICR_ORECF;
        rx_overruns++;
        rx_push(0);
    }
}

void uart_init(uint32_t baud)
{
    LL_AHB2_GRP1_EnableClock(LL_AHB2_GRP1_PERIPH_GPIOB);
    LL_APB1_GRP1_EnableClock(LL_APB1_GRP1_PERIPH_USART2);
    LL_AHB1_GRP1_EnableClock(LL_AHB1_GRP1_PERIPH_DMAMUX1);
    LL_AHB1_GRP1_EnableClock(LL_AHB1_GRP1_PERIPH_DMA1);

    LL_GPIO_InitTypeDef g = {0};
    g.Pin = LL_GPIO_PIN_3 | LL_GPIO_PIN_4;
    g.Mode = LL_GPIO_MODE_ALTERNATE;
    g.Speed = LL_GPIO_SPEED_FREQ_HIGH;
    g.OutputType = LL_GPIO_OUTPUT_PUSHPULL;
    g.Pull = LL_GPIO_PULL_UP;
    g.Alternate = LL_GPIO_AF_7;
    LL_GPIO_Init(GPIOB, &g);

    /* USART2 kernel clock = PCLK1 (default CCIPR USART2SEL = 00) */
    USART2->CR1 = 0;
    USART2->CR2 = 0;
    USART2->CR3 = USART_CR3_DMAT | USART_CR3_EIE;
    USART2->BRR = (SYSCLK_HZ + baud / 2u) / baud;   /* OVER8 = 0 */
    /* 8-byte FIFOs give slack when the high-priority power-stage ISRs run */
    USART2->CR1 = USART_CR1_FIFOEN | USART_CR1_TE | USART_CR1_RE | USART_CR1_RXNEIE_RXFNEIE | USART_CR1_UE;

    /* TX DMA: memory -> USART2_TDR, byte wide, normal mode */
    LL_DMA_SetPeriphRequest(TX_DMA, TX_DMA_CH, LL_DMAMUX_REQ_USART2_TX);
    LL_DMA_ConfigTransfer(TX_DMA, TX_DMA_CH,
        LL_DMA_DIRECTION_MEMORY_TO_PERIPH | LL_DMA_PRIORITY_LOW | LL_DMA_MODE_NORMAL |
        LL_DMA_PERIPH_NOINCREMENT | LL_DMA_MEMORY_INCREMENT |
        LL_DMA_PDATAALIGN_BYTE | LL_DMA_MDATAALIGN_BYTE);
    LL_DMA_SetPeriphAddress(TX_DMA, TX_DMA_CH, (uint32_t)&USART2->TDR);
    LL_DMA_EnableIT_TC(TX_DMA, TX_DMA_CH);
    LL_DMA_EnableIT_TE(TX_DMA, TX_DMA_CH);

    NVIC_SetPriority(DMA1_Channel1_IRQn, 5);
    NVIC_EnableIRQ(DMA1_Channel1_IRQn);
    NVIC_SetPriority(USART2_IRQn, 4);
    NVIC_EnableIRQ(USART2_IRQn);
}

size_t uart_tx_free(void)
{
    return TX_SIZE - (tx_head - tx_tail);
}

/* While a write blocks on a full ring, the main loop's slow work (protection checks) keeps
 * running through this hook, so a long output never starves protection. The IWDG is kicked
 * only while the DMA makes progress; a stalled TX drops the rest of the output. */
static void tx_wait(void)
{
    uint32_t pm = irq_save();
    tx_kick_locked();
    irq_restore(pm);
    if (s_idle_hook) s_idle_hook();
}

void uart_set_idle_hook(void (*fn)(void)) { s_idle_hook = fn; }
uint32_t uart_last_rx_ms(void) { return rx_last_ms; }

bool uart_take_rx_lost(void)
{
    bool l = rx_lost;
    rx_lost = false;
    return l;
}

void uart_write(const void *data, size_t len)
{
    const uint8_t *p = (const uint8_t *)data;
    uint32_t last_tail = tx_tail, t_progress = sys_millis();
    while (len) {
        size_t space = uart_tx_free();
        if (space == 0) {
            tx_wait();
            if (tx_tail != last_tail) {
                last_tail = tx_tail;
                t_progress = sys_millis();
                sys_wdg_kick();
            } else if (sys_millis() - t_progress > 200u) {
                return;                          /* TX stalled: drop the output */
            }
            continue;
        }
        size_t n = len < space ? len : space;
        uint32_t h = tx_head;
        for (size_t i = 0; i < n; i++) tx_buf[(h + i) & (TX_SIZE - 1)] = p[i];
        __DMB();
        tx_head = h + n;
        p += n;
        len -= n;
        uint32_t pm = irq_save();
        tx_kick_locked();
        irq_restore(pm);
    }
}

void uart_puts(const char *s) { uart_write(s, strlen(s)); }

void uart_printf(const char *fmt, ...)
{
    char buf[512];
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(buf, sizeof buf, fmt, ap);
    va_end(ap);
    if (n < 0) return;
    if ((size_t)n >= sizeof buf) n = sizeof buf - 1;
    uart_write(buf, (size_t)n);
}

void uart_flush(void)
{
    uint32_t t0 = sys_millis();
    while (tx_head != tx_tail && sys_millis() - t0 < 200u) { tx_wait(); sys_wdg_kick(); }
    t0 = sys_millis();
    while (!(USART2->ISR & USART_ISR_TC) && sys_millis() - t0 < 5u) {}
}

int uart_getc(void)
{
    uint32_t t = rx_tail;
    if (t == rx_head) return -1;
    int c = rx_buf[t & (RX_SIZE - 1)];
    rx_tail = t + 1;
    return c;
}

uint32_t uart_rx_overruns(void) { return rx_overruns; }
