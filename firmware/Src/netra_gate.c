/**
 * @file  netra_gate.c
 * @brief Turnstile control, forced-entry detection and link fail-safe.
 *
 * States
 *
 *   LOCKED    strike de-energised, contact expected closed
 *   UNLOCKED  strike energised for a bounded dwell after a grant
 *   HELD      strike energised indefinitely (operator override, e.g. evacuation)
 *   FORCED    contact opened without a grant, or stayed open past the dwell
 *
 * The forced state is latching. It clears only on an explicit lock command
 * from the command tier, so a brief door-ajar that nobody saw still leaves a
 * trace an operator has to acknowledge.
 */

#include "netra_gate.h"

#include "FreeRTOS.h"
#include "netra_config.h"
#include "task.h"

static volatile gate_state_t state = GATE_LOCKED;
static volatile gate_event_t pending_event = GATE_EV_NONE;
static volatile bool tamper_tripped;

static volatile uint32_t unlock_until_ms;
static volatile uint32_t contact_opened_at_ms;
static volatile uint32_t last_contact_irq_ms;
static volatile uint32_t last_link_ms;

/* HAL shims. */
extern void netra_hal_strike_set(bool energised);
extern bool netra_hal_contact_closed(void);
extern bool netra_hal_tamper_closed(void);
extern void netra_hal_led_set(bool on);

static uint32_t now_ms(void)
{
    return (uint32_t)(xTaskGetTickCount() * portTICK_PERIOD_MS);
}

/* Only one event is buffered — the command tier polls every second and the
 * events that matter here are rare. If a second one arrives before the first
 * is collected, the more serious one wins rather than the newer one. */
static void raise_event(gate_event_t event)
{
    if (pending_event == GATE_EV_NONE || event > pending_event) {
        pending_event = event;
    }
}

/* ── Commands ────────────────────────────────────────────────────────── */

void netra_gate_unlock(uint32_t duration_ms)
{
    if (duration_ms == 0U) {
        duration_ms = GATE_DEFAULT_UNLOCK_MS;
    }
    if (duration_ms > GATE_MAX_UNLOCK_MS) {
        duration_ms = GATE_MAX_UNLOCK_MS;
    }

    unlock_until_ms = now_ms() + duration_ms;
    state = GATE_UNLOCKED;
    netra_hal_strike_set(true);
    raise_event(GATE_EV_GRANTED);
}

void netra_gate_lock(void)
{
    unlock_until_ms = 0U;
    state = GATE_LOCKED;      /* also clears a latched FORCED */
    netra_hal_strike_set(false);
}

void netra_gate_hold_open(void)
{
    unlock_until_ms = 0U;
    state = GATE_HELD;
    netra_hal_strike_set(true);
}

gate_state_t netra_gate_state(void) { return state; }
bool netra_gate_tamper(void) { return tamper_tripped; }

gate_event_t netra_gate_take_event(void)
{
    const gate_event_t event = pending_event;
    pending_event = GATE_EV_NONE;
    return event;
}

void netra_gate_note_link_activity(void) { last_link_ms = now_ms(); }

/* ── Interrupts ──────────────────────────────────────────────────────── */

void netra_gate_on_contact_irq(void)
{
    /* Reed switches bounce for tens of milliseconds. Without this filter a
     * single door swing generates a burst of spurious forced-entry events. */
    const uint32_t t = now_ms();
    if (t - last_contact_irq_ms < GATE_DEBOUNCE_MS) {
        return;
    }
    last_contact_irq_ms = t;

    if (netra_hal_contact_closed()) {
        contact_opened_at_ms = 0U;
        return;
    }

    contact_opened_at_ms = t;

    /* Contact opened while we were locked and nobody was granted access. */
    if (state == GATE_LOCKED) {
        state = GATE_FORCED;
        raise_event(GATE_EV_FORCED);
    }
}

void netra_gate_on_rte_irq(void)
{
    /* Request-to-exit is a hardware egress path: it must work whatever the
     * command tier thinks, so it unlocks locally and only reports after. */
    netra_gate_unlock(GATE_DEFAULT_UNLOCK_MS);
    raise_event(GATE_EV_RTE);
}

void netra_gate_on_tamper_irq(void)
{
    tamper_tripped = !netra_hal_tamper_closed();
}

/* ── Task ────────────────────────────────────────────────────────────── */

void netra_gate_init(void)
{
    state = GATE_LOCKED;
    pending_event = GATE_EV_NONE;
    tamper_tripped = !netra_hal_tamper_closed();
    last_link_ms = now_ms();
    netra_hal_strike_set(false);
}

void netra_gate_task(void *argument)
{
    (void)argument;

    for (;;) {
        const uint32_t t = now_ms();

        /* Dwell expiry. */
        if (state == GATE_UNLOCKED && unlock_until_ms != 0U &&
            (int32_t)(t - unlock_until_ms) >= 0) {
            netra_hal_strike_set(false);
            unlock_until_ms = 0U;

            /* If the leaf is still open after the strike drops, someone has
             * propped it. That is a different failure from a forced entry
             * but it needs the same operator attention. */
            state = netra_hal_contact_closed() ? GATE_LOCKED : GATE_FORCED;
            if (state == GATE_FORCED) {
                raise_event(GATE_EV_FORCED);
            }
        }

        /* Held open too long without a re-grant. */
        if (contact_opened_at_ms != 0U && state != GATE_HELD &&
            (t - contact_opened_at_ms) > GATE_FORCED_TIMEOUT_MS &&
            !netra_hal_contact_closed()) {
            if (state != GATE_FORCED) {
                state = GATE_FORCED;
                raise_event(GATE_EV_FORCED);
            }
        }

        /* Link fail-safe. The command tier is unreachable, so fall back to
         * the fire strategy baked in at build time rather than guessing. */
        if ((t - last_link_ms) > NETRA_LINK_TIMEOUT_MS) {
#if GATE_FAIL_MODE == GATE_FAIL_SAFE
            if (state != GATE_HELD) {
                netra_hal_strike_set(true);
                state = GATE_HELD;
            }
#else
            if (state == GATE_UNLOCKED || state == GATE_HELD) {
                netra_hal_strike_set(false);
                state = GATE_LOCKED;
            }
#endif
        }

        /* Status LED: solid when locked and healthy, blinking otherwise, so
         * a technician can triage from the ground without a laptop. */
        static bool blink;
        blink = !blink;
        netra_hal_led_set(state == GATE_LOCKED ? true : blink);

        vTaskDelay(pdMS_TO_TICKS(100));
    }
}
