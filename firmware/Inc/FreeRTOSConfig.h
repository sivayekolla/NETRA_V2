/**
 * @file  FreeRTOSConfig.h
 * @brief FreeRTOS kernel configuration — STM32L476RGT3, Cortex-M4F.
 *
 * Sized from the task table in netra_config.h. Only the kernel features this
 * firmware actually uses are enabled; the API surface is deliberately small
 * (xTaskCreate, vTaskDelay, xTaskGetTickCount and the two failure hooks).
 */

#ifndef FREERTOS_CONFIG_H
#define FREERTOS_CONFIG_H

#if defined(__ICCARM__) || defined(__CC_ARM) || defined(__GNUC__)
#include <stdint.h>
extern uint32_t SystemCoreClock;
#endif

/* ── Scheduler ───────────────────────────────────────────────────────── */

#define configUSE_PREEMPTION                     1
#define configUSE_PORT_OPTIMISED_TASK_SELECTION  1
#define configCPU_CLOCK_HZ                       (SystemCoreClock)

/* 1 kHz. netra_config.h expresses every timeout in milliseconds, so a 1 ms
 * tick makes pdMS_TO_TICKS() exact rather than rounded. */
#define configTICK_RATE_HZ                       ((TickType_t)1000)

/* netra_config.h uses configMAX_PRIORITIES-1 down to -3, plus
 * tskIDLE_PRIORITY+1, so this must be at least 4. 7 leaves headroom. */
#define configMAX_PRIORITIES                     7

#define configMINIMAL_STACK_SIZE                 ((uint16_t)128)
#define configMAX_TASK_NAME_LEN                  16
#define configUSE_16_BIT_TICKS                   0
#define configIDLE_SHOULD_YIELD                  1

/* ── Memory ──────────────────────────────────────────────────────────── */

/* heap_4.c. The five tasks in main.c need 3968 bytes of stack in total; the
 * rest covers their TCBs, the idle task and fragmentation headroom. The audio
 * DMA buffers are statically allocated in netra_audio.c and do NOT come from
 * here, so this does not need to be large. SRAM1 is 96 KB. */
#define configTOTAL_HEAP_SIZE                    ((size_t)16384)
#define configSUPPORT_DYNAMIC_ALLOCATION          1
#define configSUPPORT_STATIC_ALLOCATION            0
#define configAPPLICATION_ALLOCATED_HEAP            0

/* ── Hooks ───────────────────────────────────────────────────────────── */

/* Both of these are implemented in main.c and route into netra_hal_error(),
 * so they must be switched on or those failures would pass silently. */
#define configUSE_MALLOC_FAILED_HOOK             1
#define configCHECK_FOR_STACK_OVERFLOW           2

#define configUSE_IDLE_HOOK                      0
#define configUSE_TICK_HOOK                      0
#define configUSE_DAEMON_TASK_STARTUP_HOOK       0

/* ── Features not used by this firmware ──────────────────────────────── */

/* timers.c is in the Makefile's source list but compiles to nothing with
 * this at 0, which avoids paying for a timer task and its stack. */
#define configUSE_TIMERS                         0
#define configUSE_MUTEXES                        1
#define configUSE_RECURSIVE_MUTEXES              0
#define configUSE_COUNTING_SEMAPHORES            0
#define configUSE_TASK_NOTIFICATIONS             1
#define configQUEUE_REGISTRY_SIZE                0
#define configUSE_TRACE_FACILITY                 0
#define configGENERATE_RUN_TIME_STATS            0
#define configUSE_CO_ROUTINES                    0

/* ── Optional API ────────────────────────────────────────────────────── */

#define INCLUDE_vTaskPrioritySet                 0
#define INCLUDE_uxTaskPriorityGet                0
#define INCLUDE_vTaskDelete                      0
#define INCLUDE_vTaskSuspend                     1
#define INCLUDE_vTaskDelayUntil                  1
#define INCLUDE_vTaskDelay                       1
#define INCLUDE_xTaskGetSchedulerState           1
#define INCLUDE_xTaskGetCurrentTaskHandle        1
#define INCLUDE_uxTaskGetStackHighWaterMark      1
#define INCLUDE_xTaskGetIdleTaskHandle           0
#define INCLUDE_eTaskGetState                    0
#define INCLUDE_xTimerPendFunctionCall           0

/* ── Cortex-M interrupt priorities ───────────────────────────────────── */

/* The STM32L4 implements 4 priority bits (16 levels). */
#define configPRIO_BITS                          4

#define configLIBRARY_LOWEST_INTERRUPT_PRIORITY  15

/* This MUST stay at 5, not lower. netra_hal.c installs its FreeRTOS-aware
 * ISRs at priorities 5 and 6 (TIM7 and USART1 and DMA1_Channel4 at 5,
 * EXTI15_10 and DMA1_Channel1 at 6). Any ISR that calls a ...FromISR() API
 * must be at a numerically greater-or-equal priority than this ceiling;
 * tightening it to 4 would make those priority-5 handlers illegal and trip
 * configASSERT inside the kernel. */
#define configLIBRARY_MAX_SYSCALL_INTERRUPT_PRIORITY 5

#define configKERNEL_INTERRUPT_PRIORITY \
    (configLIBRARY_LOWEST_INTERRUPT_PRIORITY << (8 - configPRIO_BITS))
#define configMAX_SYSCALL_INTERRUPT_PRIORITY \
    (configLIBRARY_MAX_SYSCALL_INTERRUPT_PRIORITY << (8 - configPRIO_BITS))

/* ── Assert ──────────────────────────────────────────────────────────── */

/* Halt with interrupts off so a debugger stops on the offending frame. */
#define configASSERT(x)                                     \
    if ((x) == 0) {                                         \
        taskDISABLE_INTERRUPTS();                           \
        for (;;) {                                          \
        }                                                   \
    }

/* ── Cortex-M port handler names ─────────────────────────────────────── */

/* Map the port's handlers straight onto the CMSIS vector names, overriding
 * the .weak defaults in startup_stm32l476xx.s. This is safe here only because
 * the firmware never calls HAL_Delay()/HAL_GetTick() and never calls
 * HAL_Init(), so nothing needs HAL_IncTick() on the SysTick edge. If HAL
 * timebase support is ever needed, drop xPortSysTickHandler from this list
 * and write a SysTick_Handler in stm32l4xx_it.c that calls HAL_IncTick()
 * first and then chains to xPortSysTickHandler(). */
#define vPortSVCHandler     SVC_Handler
#define xPortPendSVHandler  PendSV_Handler
#define xPortSysTickHandler SysTick_Handler

#endif /* FREERTOS_CONFIG_H */
