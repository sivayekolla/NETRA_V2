/**
 * @file  netra_gate.h
 * @brief Turnstile / access gate state machine.
 */

#ifndef NETRA_GATE_H
#define NETRA_GATE_H

#include <stdbool.h>
#include <stdint.h>

typedef enum {
    GATE_LOCKED   = 0,
    GATE_UNLOCKED = 1,
    GATE_FORCED   = 2,
    GATE_HELD     = 3,
} gate_state_t;

typedef enum {
    GATE_EV_NONE     = 0,
    GATE_EV_GRANTED  = 1,
    GATE_EV_DENIED   = 2,
    GATE_EV_FORCED   = 3,
    GATE_EV_TAILGATE = 4,
    GATE_EV_RTE      = 5,
} gate_event_t;

void         netra_gate_init(void);
void         netra_gate_task(void *argument);

/** Unlock for @p duration_ms, clamped to GATE_MAX_UNLOCK_MS. */
void         netra_gate_unlock(uint32_t duration_ms);
void         netra_gate_lock(void);
void         netra_gate_hold_open(void);

gate_state_t netra_gate_state(void);
bool         netra_gate_tamper(void);

/** Pop the most recent unreported gate event, or GATE_EV_NONE. */
gate_event_t netra_gate_take_event(void);

/** EXTI callbacks. */
void netra_gate_on_contact_irq(void);
void netra_gate_on_rte_irq(void);
void netra_gate_on_tamper_irq(void);

/** Called by the Modbus layer whenever a valid frame arrives. */
void netra_gate_note_link_activity(void);

#endif /* NETRA_GATE_H */
