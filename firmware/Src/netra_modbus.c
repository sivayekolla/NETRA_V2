/**
 * @file  netra_modbus.c
 * @brief Modbus RTU slave over RS-485.
 *
 * Supported function codes:
 *   0x03  read holding registers
 *   0x04  read input registers
 *   0x06  write single register
 *   0x10  write multiple registers
 *
 * Framing is by silence: a gap of 3.5 character times marks the end of a
 * frame. TIM7 is armed on every received byte and its expiry hands the
 * buffer to this layer. That is the standard approach and the only one that
 * works without a length field in the protocol.
 */

#include "netra_modbus.h"

#include <string.h>

/* netra_modbus_task() calls vTaskDelay()/pdMS_TO_TICKS(); netra_config.h also
 * expands configMAX_PRIORITIES in the task priority macros. */
#include "FreeRTOS.h"
#include "task.h"

#include "netra_audio.h"
#include "netra_config.h"
#include "netra_gate.h"
#include "netra_lms.h"

static uint8_t rx_buf[MODBUS_RX_BUF];
static uint8_t tx_buf[MODBUS_TX_BUF];
static volatile uint16_t rx_len;
static volatile bool frame_ready;

static uint32_t uptime_s;

extern void netra_hal_rs485_send(const uint8_t *data, uint16_t length);

/* ── CRC-16 (Modbus polynomial 0xA001, reflected) ────────────────────── */

static uint16_t crc16(const uint8_t *data, uint16_t length)
{
    uint16_t crc = 0xFFFFU;

    for (uint16_t i = 0; i < length; i++) {
        crc ^= data[i];
        for (uint8_t bit = 0; bit < 8; bit++) {
            crc = (crc & 1U) ? (uint16_t)((crc >> 1) ^ 0xA001U)
                             : (uint16_t)(crc >> 1);
        }
    }
    return crc;
}

/* ── Register access ─────────────────────────────────────────────────── */

/**
 * @brief Map a register address onto a 1-based relay channel.
 *
 * Written as a single unsigned comparison on the offset rather than the
 * obvious `addr >= BASE && addr < BASE + COUNT`. With REG_RELAY_BASE at
 * 0x0000 the lower bound of that form can never be false, so it reads as a
 * range check while being a one-sided one — and -Wtype-limits says so. Here
 * the subtraction wraps modulo 2^16 for any addr below the base, producing a
 * large offset that fails the bound. That makes this a genuine two-sided
 * check in one comparison, and it stays correct if the base ever moves.
 *
 * @return channel in 1..RELAY_COUNT, or 0 if addr is outside the window.
 */
static uint8_t relay_channel_for(uint16_t addr)
{
    const uint16_t offset = (uint16_t)(addr - REG_RELAY_BASE);
    return (offset < RELAY_COUNT) ? (uint8_t)(offset + 1U) : 0U;
}

static bool read_holding(uint16_t addr, uint16_t *value)
{
    const uint8_t channel = relay_channel_for(addr);
    if (channel != 0U) {
        *value = netra_lms_get_level(channel);
        return true;
    }
    switch (addr) {
    case REG_GATE_CMD:
        *value = (uint16_t)netra_gate_state();
        return true;
    case REG_GATE_UNLOCK_MS:
        *value = GATE_DEFAULT_UNLOCK_MS;
        return true;
    default:
        return false;
    }
}

static bool write_holding(uint16_t addr, uint16_t value)
{
    static uint16_t staged_unlock_ms = GATE_DEFAULT_UNLOCK_MS;

    const uint8_t channel = relay_channel_for(addr);
    if (channel != 0U) {
        netra_lms_set(channel, (uint8_t)value);
        return true;
    }

    switch (addr) {
    case REG_GATE_UNLOCK_MS:
        /* Staged rather than applied: the dwell must be settable before the
         * unlock command, and a write here alone must not open the gate. */
        staged_unlock_ms = value;
        return true;

    case REG_GATE_CMD:
        switch (value) {
        case 0: netra_gate_lock(); return true;
        case 1: netra_gate_unlock(staged_unlock_ms); return true;
        case 2: netra_gate_hold_open(); return true;
        default: return false;
        }

    case REG_WATCHDOG_KICK:
        return true;   /* the act of receiving a valid frame is the kick */

    default:
        return false;
    }
}

static bool read_input(uint16_t addr, uint16_t *value)
{
    acoustic_event_t event;
    const bool have_audio = netra_audio_last_event(&event);

    if (addr >= REG_WATTS_BASE && addr < REG_WATTS_BASE + RELAY_COUNT) {
        const float w = netra_lms_get_watts((uint8_t)(addr - REG_WATTS_BASE + 1));
        *value = (uint16_t)(w * 10.0f);      /* deci-watts */
        return true;
    }

    switch (addr) {
    case REG_FW_VERSION:
        *value = (uint16_t)((NETRA_FW_VERSION_MAJOR << 8) | NETRA_FW_VERSION_MINOR);
        return true;
    case REG_UPTIME_HI:
        *value = (uint16_t)(uptime_s >> 16);
        return true;
    case REG_UPTIME_LO:
        *value = (uint16_t)(uptime_s & 0xFFFFU);
        return true;
    case REG_MCU_TEMP: {
        extern float netra_hal_mcu_temp_c(void);
        *value = (uint16_t)(int16_t)(netra_hal_mcu_temp_c() * 10.0f);
        return true;
    }
    case REG_MAINS_VOLTS:
        *value = (uint16_t)(netra_lms_mains_volts() * 10.0f);
        return true;
    case REG_FAULT_BITMAP:
        *value = netra_lms_fault_bitmap();
        return true;
    case REG_GATE_STATE:
        *value = (uint16_t)netra_gate_state();
        return true;
    case REG_TAMPER:
        *value = netra_gate_tamper() ? 1U : 0U;
        return true;
    case REG_ACOUSTIC_CLASS:
        *value = have_audio ? (uint16_t)event.cls : 0U;
        return true;
    case REG_ACOUSTIC_CONF:
        *value = have_audio ? (uint16_t)(event.confidence * 100.0f) : 0U;
        return true;
    case REG_ACOUSTIC_SPL:
        *value = have_audio ? (uint16_t)(event.spl_db * 10.0f) : 0U;
        return true;
    case REG_ACOUSTIC_BEARING:
        /* -1 means unresolvable; report 0xFFFF so the master can tell that
         * apart from a genuine bearing of 0 degrees. */
        *value = (have_audio && event.bearing_deg >= 0)
                     ? (uint16_t)event.bearing_deg
                     : 0xFFFFU;
        return true;
    case REG_ACOUSTIC_SEQ:
        *value = have_audio ? (uint16_t)event.seq : 0U;
        return true;
    default:
        return false;
    }
}

/* ── Frame handling ──────────────────────────────────────────────────── */

static void send_exception(uint8_t function, uint8_t code)
{
    tx_buf[0] = MODBUS_SLAVE_ADDR;
    tx_buf[1] = (uint8_t)(function | 0x80U);
    tx_buf[2] = code;

    const uint16_t crc = crc16(tx_buf, 3);
    tx_buf[3] = (uint8_t)(crc & 0xFFU);
    tx_buf[4] = (uint8_t)(crc >> 8);

    netra_hal_rs485_send(tx_buf, 5);
}

static void handle_read(uint8_t function, const uint8_t *frame)
{
    const uint16_t start = (uint16_t)((frame[2] << 8) | frame[3]);
    const uint16_t count = (uint16_t)((frame[4] << 8) | frame[5]);

    /* Modbus caps a read at 125 registers; also bound it by our own buffer. */
    if (count == 0U || count > 125U || (3U + count * 2U + 2U) > MODBUS_TX_BUF) {
        send_exception(function, 0x03);   /* illegal data value */
        return;
    }

    tx_buf[0] = MODBUS_SLAVE_ADDR;
    tx_buf[1] = function;
    tx_buf[2] = (uint8_t)(count * 2U);

    for (uint16_t i = 0; i < count; i++) {
        uint16_t value = 0;
        const bool ok = (function == 0x03)
                            ? read_holding((uint16_t)(start + i), &value)
                            : read_input((uint16_t)(start + i), &value);
        if (!ok) {
            send_exception(function, 0x02);   /* illegal data address */
            return;
        }
        tx_buf[3 + i * 2]     = (uint8_t)(value >> 8);
        tx_buf[3 + i * 2 + 1] = (uint8_t)(value & 0xFFU);
    }

    const uint16_t length = (uint16_t)(3U + count * 2U);
    const uint16_t crc = crc16(tx_buf, length);
    tx_buf[length]     = (uint8_t)(crc & 0xFFU);
    tx_buf[length + 1] = (uint8_t)(crc >> 8);

    netra_hal_rs485_send(tx_buf, (uint16_t)(length + 2U));
}

static void handle_write_single(const uint8_t *frame)
{
    const uint16_t addr  = (uint16_t)((frame[2] << 8) | frame[3]);
    const uint16_t value = (uint16_t)((frame[4] << 8) | frame[5]);

    if (!write_holding(addr, value)) {
        send_exception(0x06, 0x02);
        return;
    }
    /* A successful single write echoes the request verbatim. */
    memcpy(tx_buf, frame, 8);
    netra_hal_rs485_send(tx_buf, 8);
}

static void handle_write_multiple(const uint8_t *frame, uint16_t length)
{
    const uint16_t start = (uint16_t)((frame[2] << 8) | frame[3]);
    const uint16_t count = (uint16_t)((frame[4] << 8) | frame[5]);
    const uint8_t  bytes = frame[6];

    if (count == 0U || bytes != count * 2U || (7U + bytes + 2U) > length) {
        send_exception(0x10, 0x03);
        return;
    }

    for (uint16_t i = 0; i < count; i++) {
        const uint16_t value =
            (uint16_t)((frame[7 + i * 2] << 8) | frame[7 + i * 2 + 1]);
        if (!write_holding((uint16_t)(start + i), value)) {
            send_exception(0x10, 0x02);
            return;
        }
    }

    tx_buf[0] = MODBUS_SLAVE_ADDR;
    tx_buf[1] = 0x10;
    tx_buf[2] = frame[2];
    tx_buf[3] = frame[3];
    tx_buf[4] = frame[4];
    tx_buf[5] = frame[5];

    const uint16_t crc = crc16(tx_buf, 6);
    tx_buf[6] = (uint8_t)(crc & 0xFFU);
    tx_buf[7] = (uint8_t)(crc >> 8);

    netra_hal_rs485_send(tx_buf, 8);
}

void netra_modbus_on_frame(const uint8_t *frame, uint16_t length)
{
    if (length < 4U) {
        return;
    }

    /* Address filter first: on a shared bus most frames aren't ours. */
    if (frame[0] != MODBUS_SLAVE_ADDR && frame[0] != 0x00U) {
        return;
    }

    const uint16_t received =
        (uint16_t)(frame[length - 2] | (frame[length - 1] << 8));
    if (received != crc16(frame, (uint16_t)(length - 2U))) {
        return;   /* corrupt frame: stay silent, let the master time out */
    }

    /* A valid frame proves the link is alive, which is what holds off the
     * gate's fail-safe. */
    netra_gate_note_link_activity();

    /* Broadcast (address 0) is write-only and never answered. */
    const bool broadcast = (frame[0] == 0x00U);

    switch (frame[1]) {
    case 0x03:
    case 0x04:
        if (!broadcast) {
            handle_read(frame[1], frame);
        }
        break;
    case 0x06:
        handle_write_single(frame);
        break;
    case 0x10:
        handle_write_multiple(frame, length);
        break;
    default:
        if (!broadcast) {
            send_exception(frame[1], 0x01);   /* illegal function */
        }
        break;
    }
}

/* ── Task ────────────────────────────────────────────────────────────── */

void netra_modbus_init(void)
{
    rx_len = 0;
    frame_ready = false;
    uptime_s = 0;
}

void netra_modbus_on_rx_byte(uint8_t byte)
{
    if (rx_len < MODBUS_RX_BUF) {
        rx_buf[rx_len++] = byte;
    }
    /* Overflow is dropped silently — a frame longer than the buffer can't be
     * one of ours, and resetting here would let a babbling node lock us out. */
}

void netra_modbus_on_t35_expiry(void)
{
    if (rx_len > 0U) {
        frame_ready = true;
    }
}

void netra_modbus_task(void *argument)
{
    (void)argument;

    extern void netra_hal_iwdg_refresh(void);
    uint32_t tick = 0;

    for (;;) {
        if (frame_ready) {
            const uint16_t length = rx_len;
            frame_ready = false;
            rx_len = 0;
            netra_modbus_on_frame(rx_buf, length);
        }

        /* The independent watchdog is refreshed from here because this task
         * is the one that must keep running for the site to stay controllable.
         * If Modbus service dies, a reset is the right outcome. */
        netra_hal_iwdg_refresh();

        if (++tick >= 1000U) {
            tick = 0;
            uptime_s++;
        }

        vTaskDelay(pdMS_TO_TICKS(1));
    }
}
