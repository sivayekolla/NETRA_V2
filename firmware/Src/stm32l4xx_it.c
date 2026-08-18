/**
 * @file  stm32l4xx_it.c
 * @brief Cortex-M fault vectors and the shared EXTI line handler.
 *
 * Deliberately narrow. Three groups of vectors are owned elsewhere and must
 * not appear here, or the link fails on duplicate symbols:
 *
 *   SVC_Handler, PendSV_Handler, SysTick_Handler
 *       Supplied by the FreeRTOS Cortex-M4F port. FreeRTOSConfig.h maps
 *       vPortSVCHandler / xPortPendSVHandler / xPortSysTickHandler onto these
 *       CMSIS names, which overrides the .weak defaults in the startup file.
 *
 *   TIM7_IRQHandler, USART1_IRQHandler,
 *   DMA1_Channel1_IRQHandler, DMA1_Channel4_IRQHandler
 *       Defined in netra_hal.c, next to the peripheral setup they belong to.
 *
 *   Everything else
 *       Left as the .weak infinite-loop defaults in startup_stm32l476xx.s.
 */

#include "stm32l4xx_hal.h"

#include "netra_config.h"

/* netra_hal.c. Records the fault site and halts; never returns. */
extern void netra_hal_error(const char *where);

/* ── Cortex-M processor faults ───────────────────────────────────────── */

void NMI_Handler(void)
{
    /* On this board NMI can only come from the clock security system, i.e.
     * the HSE crystal has stopped. The PLL has already fallen back to HSI, so
     * the core is alive but every derived timing figure — DFSDM sample rate,
     * relay PWM period, RS-485 baud — is now wrong. Nothing here can be
     * trusted, so surface it rather than limping on. */
    netra_hal_error("nmi_css");
}

void HardFault_Handler(void)
{
    netra_hal_error("hardfault");
}

void MemManage_Handler(void)
{
    netra_hal_error("memmanage");
}

void BusFault_Handler(void)
{
    netra_hal_error("busfault");
}

void UsageFault_Handler(void)
{
    netra_hal_error("usagefault");
}

void DebugMon_Handler(void)
{
    /* Reached only with a debugger attached and monitor-mode debug enabled. */
}

/* ── Peripheral interrupts ───────────────────────────────────────────── */

/**
 * @brief EXTI lines 10..15, demultiplexed.
 *
 * Three of the gate inputs sit on this shared vector (netra_hal.c:132).
 * HAL_GPIO_EXTI_IRQHandler() tests each line's pending bit and only invokes
 * HAL_GPIO_EXTI_Callback() for lines that actually fired, so calling it once
 * per configured pin is correct and costs three flag reads.
 *
 * The callback in netra_hal.c dispatches to netra_gate_on_contact_irq() and
 * netra_gate_on_rte_irq(). This runs at NVIC priority 6, which is numerically
 * above configLIBRARY_MAX_SYSCALL_INTERRUPT_PRIORITY (5), so those routines
 * may safely use the ...FromISR() kernel API.
 *
 * GATE_STRIKE_Pin is not handled here: it is a push-pull output driving the
 * lock, not an interrupt source.
 */
void EXTI15_10_IRQHandler(void)
{
    HAL_GPIO_EXTI_IRQHandler(GATE_CONTACT_Pin);
    HAL_GPIO_EXTI_IRQHandler(GATE_RTE_Pin);
    HAL_GPIO_EXTI_IRQHandler(TAMPER_Pin);
}
