/**
 * @file  netra_lms.h
 * @brief Lighting relay control and per-channel energy metering.
 */

#ifndef NETRA_LMS_H
#define NETRA_LMS_H

#include <stdbool.h>
#include <stdint.h>

#include "netra_config.h"

typedef struct {
    uint8_t  level;        /* commanded 0..100 */
    float    watts;        /* measured true RMS power */
    float    rated_watts;  /* nameplate rating of the fitting on this channel */
    bool     dimmable;
    bool     fault;        /* commanded on, drawing far less than expected */
} lms_channel_t;

void  netra_lms_init(void);
void  netra_lms_task(void *argument);

/** Command a channel. Level is clamped to 0..100; non-dimmable snaps to 0/100. */
void  netra_lms_set(uint8_t channel, uint8_t level);
uint8_t netra_lms_get_level(uint8_t channel);
float netra_lms_get_watts(uint8_t channel);
float netra_lms_mains_volts(void);

/** Bit n set = channel n+1 is faulted. */
uint8_t netra_lms_fault_bitmap(void);

/** Re-apply the retained levels after a reset. */
void  netra_lms_restore(void);

#endif /* NETRA_LMS_H */
