/* cli.h - line protocol (docs/protocol.md) */
#ifndef CLI_H
#define CLI_H

#include <stdint.h>
#include "meas.h"

void cli_init(void);
/* Feed received bytes; executes complete lines. Main loop only. */
void cli_poll(void);
/* Latest measurement (set by main loop after each processed sweep) */
void cli_set_meas(const meas_t *m, const sweep_t *s);
/* Incremented by every successful 'set' (used for sweep_ok) */
uint32_t cli_cfg_seq(void);

#endif
