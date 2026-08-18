/**
 * @file  netra_modbus.h
 * @brief Modbus RTU slave over RS-485.
 */

#ifndef NETRA_MODBUS_H
#define NETRA_MODBUS_H

#include <stdbool.h>
#include <stdint.h>

void netra_modbus_init(void);
void netra_modbus_task(void *argument);

/** Called from the USART RX interrupt, one byte per call. */
void netra_modbus_on_rx_byte(uint8_t byte);

/** Called from the TIM7 interrupt when the 3.5-char silence has elapsed. */
void netra_modbus_on_t35_expiry(void);

/** Parse and answer a complete frame. Exposed for host-side unit tests. */
void netra_modbus_on_frame(const uint8_t *frame, uint16_t length);

#endif /* NETRA_MODBUS_H */
