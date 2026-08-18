/**
 * @file  netra_audio.h
 * @brief Acoustic event detection and direction of arrival.
 */

#ifndef NETRA_AUDIO_H
#define NETRA_AUDIO_H

#include <stdbool.h>
#include <stdint.h>

typedef enum {
    ACOUSTIC_AMBIENT = 0,
    ACOUSTIC_SCREAM  = 1,
    ACOUSTIC_GLASS   = 2,
    ACOUSTIC_IMPACT  = 3,
} acoustic_class_t;

typedef struct {
    acoustic_class_t cls;
    float            confidence;   /* 0..1 */
    float            spl_db;       /* A-weighted sound pressure level */
    int16_t          bearing_deg;  /* 0..359, -1 if not resolvable */
    uint32_t         seq;          /* increments per reported event */
    uint32_t         tick_ms;
} acoustic_event_t;

/** Initialise DFSDM, DMA and the classifier. Returns false on failure. */
bool netra_audio_init(void);

/** FreeRTOS task entry. Never returns. */
void netra_audio_task(void *argument);

/**
 * Fetch the most recent reported event.
 * @return true if an event has been reported since boot.
 */
bool netra_audio_last_event(acoustic_event_t *out);

/** DMA half/full-transfer callbacks, called from the DFSDM ISR. */
void netra_audio_on_half_complete(void);
void netra_audio_on_full_complete(void);

#endif /* NETRA_AUDIO_H */
