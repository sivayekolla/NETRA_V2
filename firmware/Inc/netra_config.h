/**
 * @file    netra_config.h
 * @brief   Board configuration for the NETRA-3 field controller.
 *
 * Target: STM32L476RGT3 — Cortex-M4F @ 80 MHz, 1 MB flash, 128 KB SRAM,
 *                          LQFP64, industrial grade (-40..85 C).
 *
 * The device does three jobs on one board:
 *   1. Acoustic node   — 4x MEMS PDM mics -> DFSDM -> feature extraction ->
 *                        1D-CNN classifier -> GCC-PHAT bearing estimate
 *   2. Lighting (LMS)  — 4 relay/dimmer channels with per-channel energy
 *                        measurement, so a failed lamp is detectable
 *   3. Access gate     — turnstile strike, door contact, tamper, request-to-exit
 *
 * Uplink is RS-485 Modbus RTU to the edge node, which bridges to MQTT.
 * RS-485 was chosen over Ethernet because the gate enclosure sits 60 m from
 * the nearest switch and already has a shielded twisted pair pulled to it.
 *
 * ─────────────────────────────────────────────────────────────────────────
 * Flash budget (1 MB total):
 *   bootloader          32 KB   0x08000000
 *   slot A (active)    480 KB   0x08008000
 *   slot B (staging)   480 KB   0x08080000
 *   config / EEPROM em  32 KB   0x080F8000
 * A/B slots let an OTA fail safely: the bootloader falls back to the last
 * known-good slot if the new image doesn't set its health flag within 30 s.
 * ─────────────────────────────────────────────────────────────────────────
 */

#ifndef NETRA_CONFIG_H
#define NETRA_CONFIG_H

#include <stdbool.h>
#include <stdint.h>

/* ── Identity ─────────────────────────────────────────────────────────── */

#define NETRA_DEVICE_ID          "MCU-01"
#define NETRA_FW_VERSION_MAJOR   1
#define NETRA_FW_VERSION_MINOR   0
#define NETRA_FW_VERSION_PATCH   0
#define NETRA_HW_REV             'B'

/* ── Clock tree ───────────────────────────────────────────────────────────
 *
 * HSE 8 MHz crystal -> PLL -> 80 MHz SYSCLK (the L476's maximum).
 *
 *   PLLM = 1   ->  8 MHz  VCO input   (must land in 4..16 MHz)
 *   PLLN = 20  -> 160 MHz VCO output  (must land in 64..344 MHz)
 *   PLLR = 2   ->  80 MHz SYSCLK
 *   PLLQ = 2   ->  80 MHz PLL48M1CLK  (unused; USB is not fitted)
 *
 * At 80 MHz on a 3.3 V rail the flash needs 4 wait states with the ART
 * accelerator and prefetch enabled — see RM0351 Table 11.
 *
 * AHB  = SYSCLK / 1  = 80 MHz
 * APB1 = AHB    / 1  = 80 MHz   (TIM2..7, USART2/3, I2C, DAC)
 * APB2 = AHB    / 1  = 80 MHz   (TIM1/8/15..17, USART1, SPI1, DFSDM)
 */
#define NETRA_HSE_HZ             8000000U
#define NETRA_SYSCLK_HZ          80000000U
#define NETRA_PLL_M              1U
#define NETRA_PLL_N              20U
#define NETRA_PLL_R              2U
#define NETRA_PLL_Q              2U
#define NETRA_FLASH_LATENCY      FLASH_ACR_LATENCY_4WS

/* ── Pin map (LQFP64) ─────────────────────────────────────────────────────
 *
 * Peripheral   Signal        Pin    AF   Notes
 * ──────────   ───────────   ────   ──   ─────────────────────────────────
 * DFSDM1       CKOUT         PC2    AF6  2.048 MHz PDM clock to all mics
 * DFSDM1       DATIN1        PC1    AF6  mic 0 + mic 1 (both edges)
 * DFSDM1       DATIN3        PC7    AF6  mic 2 + mic 3 (both edges)
 * USART1       TX (RS-485)   PA9    AF7  to MAX3485 DI
 * USART1       RX (RS-485)   PA10   AF7  from MAX3485 RO
 * GPIO         RS485_DE      PA12   —    driver enable, high = transmit
 * TIM3_CH1     RELAY_1 PWM   PA6    AF2  lighting ch 1, dimmable
 * TIM3_CH2     RELAY_2 PWM   PA7    AF2  lighting ch 2, dimmable
 * TIM3_CH3     RELAY_3 PWM   PB0    AF2  lighting ch 3, dimmable
 * GPIO         RELAY_4       PB1    —    lighting ch 4, plain relay
 * ADC1_IN5     CT_SENSE_1    PA0    —    current transformer, ch 1
 * ADC1_IN6     CT_SENSE_2    PA1    —    current transformer, ch 2
 * ADC1_IN7     CT_SENSE_3    PA2    —    current transformer, ch 3
 * ADC1_IN8     CT_SENSE_4    PA3    —    current transformer, ch 4
 * ADC1_IN9     MAINS_SENSE   PA4    —    scaled mains, for voltage + zero-x
 * GPIO         GATE_STRIKE   PB10   —    turnstile solenoid, active high
 * GPIO         GATE_CONTACT  PB11   —    door position switch, EXTI11
 * GPIO         GATE_RTE      PB12   —    request-to-exit button, EXTI12
 * GPIO         TAMPER_SW     PB13   —    enclosure switch, EXTI13, pull-up
 * GPIO         LED_STATUS    PA5    —    on-board LED (Nucleo LD2)
 * I2C1         SCL / SDA     PB6/7  AF4  optional RTC + temp sensor
 * SWD          SWCLK/SWDIO   PA14/13 —   debug, do not reassign
 *
 * PA13/PA14 stay on SWD: losing debug access on a board that lives in a
 * locked enclosure 4 m up a wall is not a recoverable mistake.
 */

/* Relays / lighting */
#define RELAY_COUNT              4U
#define RELAY1_GPIO_Port         GPIOA
#define RELAY1_Pin               GPIO_PIN_6
#define RELAY2_GPIO_Port         GPIOA
#define RELAY2_Pin               GPIO_PIN_7
#define RELAY3_GPIO_Port         GPIOB
#define RELAY3_Pin               GPIO_PIN_0
#define RELAY4_GPIO_Port         GPIOB
#define RELAY4_Pin               GPIO_PIN_1

/* PWM dimming. 1 kHz is above flicker perception but low enough that cheap
 * LED drivers track it without audible whine from the inductor. */
#define RELAY_PWM_HZ             1000U
#define RELAY_PWM_PERIOD         999U     /* 80 MHz / 80 / 1000 = 1 kHz */
#define RELAY_PWM_PRESCALER      79U

/* ── Dimming interface contract ──────────────────────────────────────────
 *
 * Channels 1-3 emit a 1 kHz PWM LOGIC signal. They are NOT 0-10 V outputs and
 * nothing in this firmware converts them to one.
 *
 * Luminaire drivers must therefore accept a PWM dim input (100 Hz - 1 kHz),
 * reached through an opto-isolator because the driver sits on the mains side of
 * the barrier. Ordering 0-10 V dimmable fittings for these channels gives a
 * system that switches correctly and never dims — the failure looks like a
 * faulty luminaire, not a specification error. If 0-10 V fittings are
 * unavoidable, a PWM-to-0-10 V isolated converter is required per channel and
 * belongs in the BOM.
 *
 * Channel 4 is a bare GPIO. netra_lms_set() snaps a non-dimmable channel to
 * 0 or 100, so LT-04 must be a NON-dimmable fitting.
 */
#define LIGHT_DIM_IS_PWM         1U       /* documents the contract above */

/* Rated power per channel, watts. Used to scale the lamp-fault threshold: a
 * channel dimmed to 10 % legitimately draws a tenth of its rating, so an
 * absolute threshold would report a fault on a healthy dimmed lamp. Set these
 * to the fittings actually installed. */
#define RELAY1_RATED_WATTS       72.0f    /* LT-01 linear batten   */
#define RELAY2_RATED_WATTS       144.0f   /* LT-02 highbay         */
#define RELAY3_RATED_WATTS       144.0f   /* LT-03 highbay         */
#define RELAY4_RATED_WATTS       100.0f   /* LT-04 floodlight      */

/* Gate */
#define GATE_STRIKE_GPIO_Port    GPIOB
#define GATE_STRIKE_Pin          GPIO_PIN_10
#define GATE_CONTACT_GPIO_Port   GPIOB
#define GATE_CONTACT_Pin         GPIO_PIN_11
#define GATE_RTE_GPIO_Port       GPIOB
#define GATE_RTE_Pin             GPIO_PIN_12
#define TAMPER_GPIO_Port         GPIOB
#define TAMPER_Pin               GPIO_PIN_13
#define LED_STATUS_GPIO_Port     GPIOA
#define LED_STATUS_Pin           GPIO_PIN_5

/* Default unlock dwell. The command from the backend can override it, but
 * never beyond GATE_MAX_UNLOCK_MS — a bug upstream must not be able to hold
 * a turnstile open indefinitely. */
#define GATE_DEFAULT_UNLOCK_MS   3000U
#define GATE_MAX_UNLOCK_MS       30000U
/* Contact still open this long after the strike released = forced or propped. */
#define GATE_FORCED_TIMEOUT_MS   10000U
#define GATE_DEBOUNCE_MS         50U

/* ── Acoustic front end ──────────────────────────────────────────────────
 *
 * 4x MEMS PDM microphones (IMP34DT05) in a 60 mm square array.
 *
 * DFSDM clock 2.048 MHz, sinc3 filter, decimation 128 -> 16 kHz PCM,
 * 24-bit right-shifted to Q15. 16 kHz is the standard rate for the event
 * classes we care about; scream energy peaks at 1-4 kHz and glass break
 * has content to ~8 kHz, both inside Nyquist.
 *
 * Array spacing sets the maximum unambiguous bearing resolution. At 60 mm
 * and 343 m/s the inter-mic delay at broadside is 175 us = 2.8 samples at
 * 16 kHz, so GCC-PHAT needs sub-sample interpolation to be useful — we
 * parabolic-interpolate the correlation peak.
 */
/* CABLE LENGTH IS A HARD CONSTRAINT. PC2 carries a 2.048 MHz PDM clock and
 * PC1/PC7 carry PDM data — this is a high-speed digital bus, not an audio
 * cable. Keep the pod within about 1 m of the controller, on screened cable
 * with the screen bonded at the controller end only. A long run does not
 * degrade gracefully: it produces plausible audio with corrupt inter-mic
 * timing, which means confident and wrong bearings. If the microphones must
 * live further away, the pod needs its own MCU and a digital uplink. */
#define MIC_MAX_CABLE_M          1.0f

#define MIC_COUNT                4U
#define AUDIO_SAMPLE_RATE_HZ     16000U
#define AUDIO_FRAME_SAMPLES      512U     /* 32 ms @ 16 kHz */
#define AUDIO_FRAME_MS           32U
#define DFSDM_CLK_HZ             2048000U
#define DFSDM_DECIMATION         128U
#define MIC_SPACING_M            0.060f
#define SPEED_OF_SOUND_MPS       343.0f

/* Classifier. A 1D-CNN over 32 log-mel bands, quantised to int8 and run
 * with CMSIS-NN. Kept deliberately small: it must fit in the SRAM left over
 * after the audio buffers and finish well inside one 32 ms frame. */
#define AUDIO_N_MELS             32U
#define AUDIO_N_CLASSES          4U       /* ambient, scream, glass, impact */
#define AUDIO_CONF_THRESHOLD     0.70f
/* Dequantisation scale for the output layer's int8 logits, applied before the
 * softmax in netra_cnn.c. This is the output tensor scale emitted by the
 * post-training quantiser; tools/train_acoustic.py rewrites it alongside the
 * weight tables. The placeholder below matches the nominal int8 range used
 * during architecture bring-up and is only meaningful once real weights
 * exist — with NETRA_CNN_WEIGHTS_TRAINED at 0 nothing reads it. */
#define NETRA_CNN_LOGIT_SCALE    0.125f
/* Consecutive frames a class must win before we report it. At 32 ms per
 * frame, 3 frames is ~100 ms — long enough to reject a single-frame
 * transient like a dropped coin, short enough to stay inside the 400 ms
 * acoustic-to-alarm budget. */
#define AUDIO_CONFIRM_FRAMES     3U
/* Don't re-report the same class more than once per this interval. */
#define AUDIO_REPORT_HOLDOFF_MS  5000U

/* Sound pressure calibration. IMP34DT05 sensitivity is -26 dBFS at 94 dB SPL,
 * so full scale corresponds to 120 dB SPL. */
#define MIC_DBFS_AT_94DB         (-26.0f)
#define MIC_SPL_FULL_SCALE_DB    120.0f

/* ── Energy metering ─────────────────────────────────────────────────────
 *
 * One split-core CT per lighting channel. We sample at 8 kHz and compute true
 * RMS over 20 mains cycles (400 ms at 50 Hz), which averages out flicker from
 * dimming.
 *
 * SIZE THE CT TO THE CIRCUIT, not to the switchgear. These channels draw
 * 0.31-0.63 A at 230 V. A 100 A CT (SCT-013-000) into a 33 ohm burden puts a
 * 144 W channel at 10 mV RMS — about 18 ADC counts, 0.6 % of the CT's range,
 * below its specified accuracy band, and it makes a dead lamp undetectable.
 * The shipped configuration is a 5 A voltage-output CT.
 */
#define ADC_SAMPLE_RATE_HZ       8000U
#define MAINS_FREQ_HZ            50U
#define RMS_WINDOW_CYCLES        20U
#define ADC_VREF_MV              3300U
#define ADC_FULL_SCALE           4095U

/* Primary amps per volt at the ADC pin. One constant covers both CT families:
 *
 *   voltage-output CT  SCT-013-005, 1 V at 5 A          -> 5.0
 *                      SCT-013-020, 1 V at 20 A         -> 20.0
 *   current-output CT  SCT-013-000 (100 A : 50 mA)      -> turns / burden,
 *                      e.g. 2000 / 1000 ohm             -> 2.0
 *
 * A voltage-output part is preferred: the burden is internal, so an open
 * secondary cannot develop a dangerous voltage, and at 5 A full scale the
 * output never clips the 3.3 V window even at rated current.
 *
 * Verify against the check in 10_Firmware_Guide.md: a known 60 W load must read
 * 580-620 in register 0x0110. If it does not, this constant is wrong.
 */
#define CT_AMPS_PER_VOLT         5.0f

/* Total attenuation from mains to the ADC pin: the isolation transformer ratio
 * multiplied by the resistor divider after it. Was hard-coded as 1000.0 inside
 * netra_lms.c, which silently disagreed with every divider anyone actually
 * specified. 230 V : 9 V (25.6:1) followed by 150k/3.9k (39.5:1) gives 1009:1.
 *
 * Transformer ratios are loose off-load, so CALIBRATE this during commissioning:
 * set it to (reference meter volts) / (reported volts) x this value.
 */
#define MAINS_SENSE_RATIO        1009.0f

/* Lamp-fault detection.
 *
 * A channel commanded on but drawing far less than its rating has a failed lamp
 * or driver. The threshold is a FRACTION of the expected draw, not an absolute
 * figure: a channel dimmed to 10 % legitimately draws a tenth of its rating, so
 * an absolute limit reports a fault on a healthy dimmed lamp.
 *
 * The absolute floor keeps the test above the measurement noise. Below roughly
 * 2 W the RMS estimate is dominated by ADC noise and any comparison is a coin
 * toss, so a channel whose expected draw is under the floor is not judged.
 */
#define LAMP_FAULT_FRACTION      0.25f    /* fault below 25 % of expected */
#define LAMP_FAULT_FLOOR_WATTS   2.0f     /* never judge below this       */

/* ── Metering mode ───────────────────────────────────────────────────────
 *
 * AC (production): the CT output is an AC waveform riding on the mid-rail
 * bias, so power comes from a true-RMS calculation with the measured mean
 * removed. Removing the *measured* mean rather than assuming VREF/2 matters,
 * because the bias divider has real tolerance and assuming the ideal value
 * shows up as a phantom couple of watts on an unloaded channel.
 *
 * DC (bench, Build A): there is no AC component to measure. The load is DC and
 * the only alternating content is PWM ripple, so the RMS-with-mean-removed
 * path would report ripple amplitude and not load current — a number that
 * moves when you dim and means nothing. In DC mode the current is the mean
 * displacement from the sensor's zero-current output, which also averages the
 * PWM duty cycle, and mean current is exactly what the load consumes.
 *
 * A hall sensor's zero point must be given because there is no AC waveform to
 * infer it from: ACS712 at 5 V outputs VCC/2 = 2500 mV, halved to 1250 mV by
 * the mandatory 2:1 divider in front of a 3.3 V ADC input.
 */
#define METER_MODE_AC            0U
#define METER_MODE_DC            1U
#define METER_MODE               METER_MODE_AC
#define METER_DC_ZERO_MV         1250.0f  /* ACS712-05B at 5 V, after ÷2 */
#define METER_DC_RAIL_V          12.0f    /* no mains tap on a DC bench  */

/* ── RS-485 / Modbus RTU ─────────────────────────────────────────────────
 *
 * 115200 8N1. At that rate the Modbus 3.5-character inter-frame gap is
 * ~304 us; we use TIM7 to time it. The DE pin must be released within one
 * character time of the last stop bit or the master's reply collides.
 *
 * PHYSICAL LAYER, and it differs between builds. The production run is 60 m of
 * screened twisted pair, which at 115200 is a transmission line:
 *
 *   120 ohm termination   at BOTH ends. One or three terminators gives
 *                         reflections that fail CRC intermittently — the
 *                         hardest fault to find on an enclosure up a wall.
 *   fail-safe bias        680 ohm A->3V3 and 680 ohm B->GND, at ONE end only.
 *                         Without it the idle line floats and noise decodes as
 *                         start bits, so the bus works until the site is busy.
 *   screen                bonded to earth at one end only.
 *   reference             carry signal ground in the same cable. RS-485 is
 *                         differential, not ground-independent.
 *
 * A sub-metre bench link needs neither terminator nor bias; fitting them there
 * just loads the driver.
 */
#define RS485_BAUD               115200U
#define RS485_DE_GPIO_Port       GPIOA
#define RS485_DE_Pin             GPIO_PIN_12
#define MODBUS_SLAVE_ADDR        0x01U
#define MODBUS_T35_US            304U
#define MODBUS_RX_BUF            256U
#define MODBUS_TX_BUF            256U

/* ── Modbus register map ─────────────────────────────────────────────────
 *
 * Holding registers (FC 03 read / FC 06 write / FC 16 write multiple)
 *   0x0000  relay 1 level        0..100
 *   0x0001  relay 2 level        0..100
 *   0x0002  relay 3 level        0..100
 *   0x0003  relay 4 level        0..100
 *   0x0010  gate command         0 = lock, 1 = unlock, 2 = hold open
 *   0x0011  gate unlock ms       500..30000
 *   0x0020  watchdog kick        write any value; see NETRA_LINK_TIMEOUT_MS
 *
 * Input registers (FC 04, read only)
 *   0x0100  firmware version     (major << 8) | minor
 *   0x0101  uptime seconds hi
 *   0x0102  uptime seconds lo
 *   0x0103  MCU temperature      deci-degrees C
 *   0x0110..0x0113  channel watts     deci-watts
 *   0x0114  mains voltage        deci-volts
 *   0x0115  channel fault bitmap bit n = channel n+1 faulted
 *   0x0120  gate state           0 = locked, 1 = unlocked, 2 = forced
 *   0x0121  tamper               0 = closed, 1 = tripped
 *   0x0130  last acoustic class  0..3
 *   0x0131  last acoustic conf   percent
 *   0x0132  last acoustic SPL    deci-dB
 *   0x0133  last acoustic bearing degrees, 0..359
 *   0x0134  acoustic event seq   increments per reported event
 */
#define REG_RELAY_BASE           0x0000U
#define REG_GATE_CMD             0x0010U
#define REG_GATE_UNLOCK_MS       0x0011U
#define REG_WATCHDOG_KICK        0x0020U
#define REG_FW_VERSION           0x0100U
#define REG_UPTIME_HI            0x0101U
#define REG_UPTIME_LO            0x0102U
#define REG_MCU_TEMP             0x0103U
#define REG_WATTS_BASE           0x0110U
#define REG_MAINS_VOLTS          0x0114U
#define REG_FAULT_BITMAP         0x0115U
#define REG_GATE_STATE           0x0120U
#define REG_TAMPER               0x0121U
#define REG_ACOUSTIC_CLASS       0x0130U
#define REG_ACOUSTIC_CONF        0x0131U
#define REG_ACOUSTIC_SPL         0x0132U
#define REG_ACOUSTIC_BEARING     0x0133U
#define REG_ACOUSTIC_SEQ         0x0134U

/* ── Fail-safe behaviour ─────────────────────────────────────────────────
 *
 * If the edge node stops talking to us we must not leave the site in an
 * arbitrary state. After NETRA_LINK_TIMEOUT_MS with no valid Modbus frame:
 *
 *   lighting — hold the last commanded level. Going dark would be worse
 *              than a stale schedule, and a stuck-on lamp is only a cost.
 *   gate     — revert to the configured fail mode. GATE_FAIL_SAFE unlocks
 *              (fire egress); GATE_FAIL_SECURE locks. This is a build-time
 *              choice because it follows from the fire strategy for the
 *              door, not from anything software should decide at runtime.
 *
 * The independent watchdog runs regardless and resets the MCU if the main
 * loop stalls; the relay states survive a reset because they're re-applied
 * from the retained config block on boot.
 */
#define NETRA_LINK_TIMEOUT_MS    30000U
#define GATE_FAIL_SAFE           1
#define GATE_FAIL_SECURE         0
#define GATE_FAIL_MODE           GATE_FAIL_SAFE
#define IWDG_TIMEOUT_MS          4000U

/* ── FreeRTOS task layout ────────────────────────────────────────────────
 *
 * Priorities are ordered by deadline, not importance. Audio has a hard
 * 32 ms deadline (miss it and the DFSDM DMA overruns), Modbus has a soft
 * one, and metering can slip a whole cycle without anyone noticing.
 */
#define TASK_AUDIO_PRIORITY      (configMAX_PRIORITIES - 1)
#define TASK_AUDIO_STACK         2048U
#define TASK_MODBUS_PRIORITY     (configMAX_PRIORITIES - 2)
#define TASK_MODBUS_STACK        512U
#define TASK_GATE_PRIORITY       (configMAX_PRIORITIES - 2)
#define TASK_GATE_STACK          384U
#define TASK_METER_PRIORITY      (configMAX_PRIORITIES - 3)
#define TASK_METER_STACK         512U
#define TASK_HOUSEKEEP_PRIORITY  (tskIDLE_PRIORITY + 1)
#define TASK_HOUSEKEEP_STACK     512U

#endif /* NETRA_CONFIG_H */
