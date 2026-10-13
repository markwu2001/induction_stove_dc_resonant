/* uart.h - USART2 <-> ST-LINK VCP. DMA-driven TX ring, IRQ-driven RX ring.
 * All functions except the IRQ handlers are for main-loop (thread) context only. */
#ifndef UART_H
#define UART_H

#include <stdint.h>
#include <stddef.h>
#include <stdbool.h>

#ifndef UART_BAUD
#define UART_BAUD 1000000u
#endif

void uart_init(uint32_t baud);
/* Queue bytes for transmission. Blocks (kicking the watchdog) while the TX ring is full. */
void uart_write(const void *data, size_t len);
void uart_puts(const char *s);
/* printf-style; output is truncated at 512 bytes per call */
void uart_printf(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
/* Block until everything queued has been shifted out. */
void uart_flush(void);
/* Bytes free in the TX ring */
size_t uart_tx_free(void);
/* Returns next received byte or -1 if none. */
int uart_getc(void);
uint32_t uart_rx_overruns(void);
/* True (once) if received bytes were dropped since the last call (ring overflow) */
bool uart_take_rx_lost(void);
/* A received byte value 0 marks a framing/noise/overrun error at that point of the stream */
/* sys_millis() of the last received byte */
uint32_t uart_last_rx_ms(void);
/* Called repeatedly while a write waits for TX space (main-loop slow work) */
void uart_set_idle_hook(void (*fn)(void));

#endif
