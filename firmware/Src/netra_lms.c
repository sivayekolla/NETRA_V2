/**
 * @file  netra_lms.c
 * @brief Lighting control and energy metering.
 *
 * Channels 1-3 are PWM-dimmable via TIM3; channel 4 is a plain relay on a
 * GPIO. Each channel has a split-core current transformer feeding ADC1, and
 * a scaled mains tap gives voltage, so we can report real power and spot a
 * lamp that has been commanded on but isn't drawing.
 *
 * That fault detection is the reason the metering exists at all. A street or
 * concourse light that has failed looks identical to a working one from the
 * command tier — the relay is closed either way. Measuring the load is the
 * only way the ICCC learns about a dead lamp without someone walking the site.
 */

#include "netra_lms.h"

#include <math.h>
#include <string.h>

#include "FreeRTOS.h"
#include "netra_config.h"
#include "task.h"

/* Retained across a warm reset so the site doesn't go dark on a watchdog
 * reboot. Placed in the no-init section by the linker script. */
__attribute__((section(".noinit"))) static uint8_t retained_level[RELAY_COUNT];
__attribute__((section(".noinit"))) static uint32_t retained_magic;

#define RETAINED_MAGIC 0x4E455452UL   /* "NETR" */

static lms_channel_t channels[RELAY_COUNT];
static float mains_volts;

/* ADC samples one full mains window per channel: 8 kHz over 20 cycles at
 * 50 Hz is 3200 samples. We interleave 5 inputs, so 640 per channel. */
#define SAMPLES_PER_CHANNEL \
    ((ADC_SAMPLE_RATE_HZ * RMS_WINDOW_CYCLES) / (MAINS_FREQ_HZ * (RELAY_COUNT + 1)))

static uint16_t adc_dma[SAMPLES_PER_CHANNEL * (RELAY_COUNT + 1)];

/* HAL shims, implemented in netra_hal.c. */
extern void netra_hal_pwm_set(uint8_t channel, uint16_t compare);
extern void netra_hal_relay_set(uint8_t channel, bool on);
extern bool netra_hal_adc_start(uint16_t *buffer, uint32_t length);
extern bool netra_hal_adc_ready(void);

/* ── Conversion ──────────────────────────────────────────────────────── */

/** ADC counts -> volts at the pin. */
static inline float counts_to_volts(float counts)
{
    return (counts * ((float)ADC_VREF_MV / 1000.0f)) / (float)ADC_FULL_SCALE;
}

/** Mean of one interleaved ADC channel, in counts. */
static float channel_mean_counts(uint8_t index)
{
    const uint32_t stride = RELAY_COUNT + 1;
    uint32_t sum = 0;

    for (uint32_t i = 0; i < SAMPLES_PER_CHANNEL; i++) {
        sum += adc_dma[i * stride + index];
    }
    return (float)sum / (float)SAMPLES_PER_CHANNEL;
}

/**
 * Current through one channel, in amps.
 *
 * AC (production): true RMS with the measured mean removed. Subtracting the
 * measured mean rather than assuming exactly VREF/2 matters — the bias divider
 * has real tolerance, and assuming the ideal value shows up as a phantom ~2 W
 * on an unloaded channel.
 *
 * DC (bench): the mean displacement from the sensor's zero-current output. An
 * RMS-with-mean-removed measurement on a DC rail returns the PWM ripple
 * amplitude and not the load current, which is a number that changes when you
 * dim and means nothing. See METER_MODE.
 */
static float channel_amps(uint8_t index)
{
    const float mean = channel_mean_counts(index);

#if METER_MODE == METER_MODE_DC
    const float mean_mv = mean * ((float)ADC_VREF_MV) / (float)ADC_FULL_SCALE;
    /* Magnitude: a bidirectional hall sensor signs the current by which way it
     * flows through the sensor, which is a wiring detail, not information about
     * the load. */
    const float delta_v = fabsf(mean_mv - METER_DC_ZERO_MV) / 1000.0f;
    return delta_v * CT_AMPS_PER_VOLT;
#else
    const uint32_t stride = RELAY_COUNT + 1;
    float acc = 0.0f;

    for (uint32_t i = 0; i < SAMPLES_PER_CHANNEL; i++) {
        const float d = (float)adc_dma[i * stride + index] - mean;
        acc += d * d;
    }
    const float rms_counts = sqrtf(acc / (float)SAMPLES_PER_CHANNEL);

    /* One constant rather than a turns ratio and a burden, because the CT may
     * be a voltage-output part with the burden built in. See CT_AMPS_PER_VOLT. */
    return counts_to_volts(rms_counts) * CT_AMPS_PER_VOLT;
#endif
}

static float supply_volts(void)
{
#if METER_MODE == METER_MODE_DC
    /* A DC bench has no mains tap and no sense transformer. Report the nominal
     * rail so register 0x0114 is honest rather than absent. */
    return METER_DC_RAIL_V;
#else
    const uint32_t stride = RELAY_COUNT + 1;
    const uint32_t index = RELAY_COUNT;   /* mains tap is the last input */

    const float mean = channel_mean_counts((uint8_t)index);

    float acc = 0.0f;
    for (uint32_t i = 0; i < SAMPLES_PER_CHANNEL; i++) {
        const float d = (float)adc_dma[i * stride + index] - mean;
        acc += d * d;
    }
    const float rms_counts = sqrtf(acc / (float)SAMPLES_PER_CHANNEL);

    /* Transformer ratio times the divider after it, as one calibrated number.
     * This was a hard-coded 1000.0 that matched no specified divider network. */
    return counts_to_volts(rms_counts) * MAINS_SENSE_RATIO;
#endif
}

/* ── Control ─────────────────────────────────────────────────────────── */

void netra_lms_set(uint8_t channel, uint8_t level)
{
    if (channel == 0 || channel > RELAY_COUNT) {
        return;
    }
    const uint8_t idx = channel - 1;

    if (level > 100) {
        level = 100;
    }
    if (!channels[idx].dimmable) {
        level = (level > 0) ? 100 : 0;
    }

    channels[idx].level = level;
    retained_level[idx] = level;
    retained_magic = RETAINED_MAGIC;

    if (channels[idx].dimmable) {
        const uint16_t compare =
            (uint16_t)(((uint32_t)level * RELAY_PWM_PERIOD) / 100U);
        netra_hal_pwm_set(channel, compare);
    } else {
        netra_hal_relay_set(channel, level > 0);
    }

    /* Clear any stale fault: the next metering pass decides afresh. */
    channels[idx].fault = false;
}

uint8_t netra_lms_get_level(uint8_t channel)
{
    if (channel == 0 || channel > RELAY_COUNT) return 0;
    return channels[channel - 1].level;
}

float netra_lms_get_watts(uint8_t channel)
{
    if (channel == 0 || channel > RELAY_COUNT) return 0.0f;
    return channels[channel - 1].watts;
}

float netra_lms_mains_volts(void) { return mains_volts; }

uint8_t netra_lms_fault_bitmap(void)
{
    uint8_t bitmap = 0;
    for (uint8_t i = 0; i < RELAY_COUNT; i++) {
        if (channels[i].fault) {
            bitmap |= (uint8_t)(1U << i);
        }
    }
    return bitmap;
}

void netra_lms_restore(void)
{
    if (retained_magic != RETAINED_MAGIC) {
        /* Cold boot or corrupted retention: start dark and let the
         * scheduler on the command tier drive us to the right state. */
        memset(retained_level, 0, sizeof(retained_level));
        retained_magic = RETAINED_MAGIC;
    }
    for (uint8_t ch = 1; ch <= RELAY_COUNT; ch++) {
        netra_lms_set(ch, retained_level[ch - 1]);
    }
}

void netra_lms_init(void)
{
    memset(channels, 0, sizeof(channels));

    /* Channels 1-3 are on TIM3 PWM outputs; channel 4 is a bare relay, so its
     * fitting must be non-dimmable — netra_lms_set() snaps it to 0 or 100. */
    channels[0].dimmable = true;
    channels[1].dimmable = true;
    channels[2].dimmable = true;
    channels[3].dimmable = false;

    /* Nameplate ratings, used to scale the lamp-fault threshold. */
    channels[0].rated_watts = RELAY1_RATED_WATTS;
    channels[1].rated_watts = RELAY2_RATED_WATTS;
    channels[2].rated_watts = RELAY3_RATED_WATTS;
    channels[3].rated_watts = RELAY4_RATED_WATTS;

    netra_hal_adc_start(adc_dma, sizeof(adc_dma) / sizeof(adc_dma[0]));
    netra_lms_restore();
}

/* ── Task ────────────────────────────────────────────────────────────── */

void netra_lms_task(void *argument)
{
    (void)argument;

    for (;;) {
        /* One full RMS window is 400 ms; sample a little slower than that
         * so we always read a complete, settled buffer. */
        vTaskDelay(pdMS_TO_TICKS(500));

        if (!netra_hal_adc_ready()) {
            continue;
        }

        mains_volts = supply_volts();

        for (uint8_t i = 0; i < RELAY_COUNT; i++) {
            const float amps = channel_amps(i);

            /* Lighting loads are close enough to unity power factor that a
             * real power-factor measurement isn't worth the phase-tracking
             * complexity here — apparent power is within a few percent. */
            channels[i].watts = amps * mains_volts;

            /* Fault against the draw this channel SHOULD have at its commanded
             * level, not against a fixed number of watts. A channel dimmed to
             * 10 % legitimately draws a tenth of its rating, and an absolute
             * threshold reports a healthy dimmed lamp as failed.
             *
             * Channels whose expected draw is under the noise floor are not
             * judged at all: below a couple of watts the RMS estimate is mostly
             * ADC noise and any comparison is a coin toss. A very deeply dimmed
             * lamp is therefore unmonitored rather than falsely faulted, which
             * is the right way round — a false fault sends someone up a ladder
             * for nothing and teaches operators to ignore the flag. */
            const float expected =
                channels[i].rated_watts * ((float)channels[i].level / 100.0f);

            channels[i].fault =
                (channels[i].level > 0) &&
                (expected >= LAMP_FAULT_FLOOR_WATTS) &&
                (channels[i].watts < expected * LAMP_FAULT_FRACTION);
        }
    }
}
