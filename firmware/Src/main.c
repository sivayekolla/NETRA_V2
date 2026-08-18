/**
 * @file  main.c
 * @brief NETRA-3 field controller — STM32L476RGT3.
 *
 * Boot order matters here:
 *   1. clocks and flash latency, before anything touches a peripheral
 *   2. GPIO, with the strike explicitly de-energised
 *   3. lighting, restoring retained levels so a watchdog reset doesn't
 *      darken the site
 *   4. audio, which claims the largest DMA buffers
 *   5. the watchdog, last — arming it before init completes would reset us
 *      mid-bring-up on a slow cold start
 */

#include <stdbool.h>
#include <stdint.h>

#include "FreeRTOS.h"
#include "netra_audio.h"
#include "netra_config.h"
#include "netra_gate.h"
#include "netra_lms.h"
#include "netra_modbus.h"
#include "task.h"

/* Implemented in netra_hal.c. */
extern void netra_hal_clock_init(void);
extern void netra_hal_gpio_init(void);
extern void netra_hal_uart_init(void);
extern void netra_hal_timers_init(void);
extern void netra_hal_iwdg_init(void);
extern void netra_hal_error(const char *where);

/* Read over Modbus so the command tier can tell a silent microphone array
 * from a healthy one that simply has nothing to report. */
bool audio_available;

static void housekeeping_task(void *argument)
{
    (void)argument;

    for (;;) {
        /* Nothing time-critical lives here; it exists so the idle hook has
         * a low-priority peer to hand control to and so future periodic
         * chores have somewhere obvious to go. */
        vTaskDelay(pdMS_TO_TICKS(1000));
    }
}

int main(void)
{
    netra_hal_clock_init();
    netra_hal_gpio_init();
    netra_hal_timers_init();
    netra_hal_uart_init();

    netra_modbus_init();
    netra_gate_init();
    netra_lms_init();

    /* The board is still useful for lighting and the gate without the
     * acoustic front end, so record the failure and carry on rather than
     * halting. Register 0x0130 will simply never report an event, which the
     * command tier surfaces as a degraded subsystem. */
    audio_available = netra_audio_init();

    netra_hal_iwdg_init();

    BaseType_t ok = pdPASS;

    ok &= xTaskCreate(netra_audio_task, "audio", TASK_AUDIO_STACK / 4, NULL,
                      TASK_AUDIO_PRIORITY, NULL);
    ok &= xTaskCreate(netra_modbus_task, "modbus", TASK_MODBUS_STACK / 4, NULL,
                      TASK_MODBUS_PRIORITY, NULL);
    ok &= xTaskCreate(netra_gate_task, "gate", TASK_GATE_STACK / 4, NULL,
                      TASK_GATE_PRIORITY, NULL);
    ok &= xTaskCreate(netra_lms_task, "meter", TASK_METER_STACK / 4, NULL,
                      TASK_METER_PRIORITY, NULL);
    ok &= xTaskCreate(housekeeping_task, "house", TASK_HOUSEKEEP_STACK / 4,
                      NULL, TASK_HOUSEKEEP_PRIORITY, NULL);

    if (ok != pdPASS) {
        netra_hal_error("task_create");
    }

    vTaskStartScheduler();

    /* Only reached if the scheduler ran out of heap. */
    netra_hal_error("scheduler_exit");
    for (;;) {
    }
}

/* ── FreeRTOS hooks ──────────────────────────────────────────────────── */

void vApplicationStackOverflowHook(TaskHandle_t task, char *name)
{
    (void)task;
    netra_hal_error(name);
}

void vApplicationMallocFailedHook(void)
{
    netra_hal_error("malloc");
}
