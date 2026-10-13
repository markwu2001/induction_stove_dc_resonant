/* params.h - named parameter table over g_cfg (see docs/protocol.md) */
#ifndef PARAMS_H
#define PARAMS_H

#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>

typedef enum { PT_F = 0, PT_I, PT_B, PT_E } ptype_t;
enum { PF_RO = 1u << 0, PF_LIVE = 1u << 1 };
enum { G_PWM = 1u << 0, G_PROT = 1u << 1, G_SAMP = 1u << 2, G_CTRL = 1u << 3, G_CAL = 1u << 4 };

typedef struct {
    const char *name;
    uint8_t type;
    uint8_t flags;
    uint8_t group;
    uint16_t offset;          /* offset in cfg_t */
    float min, max;
    const char *unit;
    const char *const *enums; /* NULL-terminated, for PT_E */
    const char *desc;
} param_t;

extern const param_t g_params[];
extern const size_t g_nparams;

const param_t *param_find(const char *name);
/* Format the value of p (from cfg) into buf; returns buf */
char *param_format(const param_t *p, const void *cfg, char *buf, size_t len);
/* Parse and validate value text for p into cfg. Returns 0 or an error code, *why set. */
int param_parse(const param_t *p, void *cfg, const char *text, const char **why);

/* Apply 'set name value [name value ...]' all-or-nothing. On success commits to g_cfg,
 * publishes changed groups and writes "name=value ..." into out. */
int params_set(int argc, char **argv, char *out, size_t outlen, const char **why, uint32_t *groups_out);
/* Publish all groups (boot) */
void params_apply_all(void);

#endif
