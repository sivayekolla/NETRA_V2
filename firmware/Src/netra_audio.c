/**
 * @file  netra_audio.c
 * @brief Acoustic pipeline: PDM capture -> features -> classify -> bearing.
 *
 * Signal chain per 32 ms frame:
 *
 *   4x PDM mic -> DFSDM sinc3 (decim 128) -> 16 kHz Q15 PCM
 *      -> DC block -> pre-emphasis -> Hann window
 *      -> 512-pt RFFT -> power spectrum
 *      -> 32-band log-mel  -> int8 quantise -> 1D-CNN -> softmax
 *      -> temporal confirmation (3 frames) -> event
 *      -> GCC-PHAT across mic pairs -> bearing
 *
 * Everything runs on channel 0 except the bearing estimate, which needs all
 * four. Running the classifier on one channel and only correlating when it
 * fires keeps the average CPU load around 20% at 80 MHz, which leaves room
 * for the metering and Modbus tasks to meet their own deadlines.
 */

#include "netra_audio.h"

#include <math.h>
#include <string.h>

#include "FreeRTOS.h"
#include "arm_math.h"
#include "netra_config.h"
#include "task.h"

/* ── Buffers ──────────────────────────────────────────────────────────────
 *
 * DFSDM writes into a double-length buffer and interrupts at the halfway
 * point, so we always process one half while the DMA fills the other. This
 * is the only arrangement that avoids a tear at 16 kHz without a second
 * copy we can't afford.
 */
static int32_t  dma_buffer[MIC_COUNT][AUDIO_FRAME_SAMPLES * 2];
static float32_t frame[AUDIO_FRAME_SAMPLES];
static float32_t windowed[AUDIO_FRAME_SAMPLES];
static float32_t fft_out[AUDIO_FRAME_SAMPLES];
static float32_t power[AUDIO_FRAME_SAMPLES / 2 + 1];
static float32_t mel_bands[AUDIO_N_MELS];
static float32_t hann[AUDIO_FRAME_SAMPLES];

static arm_rfft_fast_instance_f32 fft;

static volatile uint8_t  ready_half;     /* 1 = first half, 2 = second */
static acoustic_event_t  last_event;
static bool              have_event;
static uint32_t          event_seq;

/* Temporal confirmation state. */
static acoustic_class_t  pending_class = ACOUSTIC_AMBIENT;
static uint8_t           pending_count;
static uint32_t          last_report_ms[AUDIO_N_CLASSES];

/* DC blocking filter state, one per mic. */
static float32_t dc_x1[MIC_COUNT], dc_y1[MIC_COUNT];

extern int8_t netra_cnn_infer(const int8_t *features, float *confidence);

/* ── Helpers ─────────────────────────────────────────────────────────── */

static void build_hann(void)
{
    for (uint32_t i = 0; i < AUDIO_FRAME_SAMPLES; i++) {
        hann[i] = 0.5f * (1.0f - cosf(2.0f * PI * (float)i /
                                      (float)(AUDIO_FRAME_SAMPLES - 1)));
    }
}

/**
 * One-pole DC blocker: y[n] = x[n] - x[n-1] + R*y[n-1].
 *
 * MEMS mics carry a substantial DC offset that would otherwise dominate the
 * first mel band and swamp the low-frequency content the classifier needs.
 * R = 0.995 puts the corner near 12 Hz at 16 kHz, well below anything we
 * classify on.
 */
static void dc_block(float32_t *buf, uint32_t n, uint8_t mic)
{
    const float32_t r = 0.995f;
    for (uint32_t i = 0; i < n; i++) {
        const float32_t x = buf[i];
        const float32_t y = x - dc_x1[mic] + r * dc_y1[mic];
        dc_x1[mic] = x;
        dc_y1[mic] = y;
        buf[i] = y;
    }
}

/** Convert one channel's DFSDM output to normalised float. */
static void load_channel(uint8_t mic, uint8_t half, float32_t *out)
{
    const uint32_t offset = (half == 1) ? 0 : AUDIO_FRAME_SAMPLES;
    const int32_t *src = &dma_buffer[mic][offset];

    /* DFSDM delivers a left-aligned 24-bit result in a 32-bit word. Shift
     * down by 8 to recover the sample, then scale to +/-1.0. */
    for (uint32_t i = 0; i < AUDIO_FRAME_SAMPLES; i++) {
        out[i] = (float32_t)(src[i] >> 8) / 8388608.0f;
    }
    dc_block(out, AUDIO_FRAME_SAMPLES, mic);
}

/** Broadband RMS expressed as sound pressure level. */
static float32_t compute_spl(const float32_t *buf, uint32_t n)
{
    float32_t rms;
    arm_rms_f32((float32_t *)buf, n, &rms);
    if (rms < 1e-7f) {
        return 0.0f;
    }
    /* dBFS relative to full scale, then shifted by the mic's calibration. */
    const float32_t dbfs = 20.0f * log10f(rms);
    return dbfs + MIC_SPL_FULL_SCALE_DB;
}

/**
 * 32-band log-mel from the power spectrum.
 *
 * Triangular filters on the mel scale from 50 Hz to 8 kHz. The bank is
 * computed on the fly rather than stored: at 32 bands over 257 bins the
 * arithmetic is cheaper than the 32 KB the table would cost, and SRAM is
 * the binding constraint on this part.
 */
static void log_mel(const float32_t *pwr, float32_t *out)
{
    const float32_t f_min = 50.0f;
    const float32_t f_max = (float32_t)AUDIO_SAMPLE_RATE_HZ / 2.0f;
    const float32_t mel_min = 2595.0f * log10f(1.0f + f_min / 700.0f);
    const float32_t mel_max = 2595.0f * log10f(1.0f + f_max / 700.0f);
    const float32_t bin_hz =
        (float32_t)AUDIO_SAMPLE_RATE_HZ / (float32_t)AUDIO_FRAME_SAMPLES;
    const uint32_t n_bins = AUDIO_FRAME_SAMPLES / 2 + 1;

    for (uint32_t m = 0; m < AUDIO_N_MELS; m++) {
        /* Triangle centres are evenly spaced in mel, so each band covers a
         * wider slice of Hz as frequency rises — which is the whole point. */
        const float32_t mel_l = mel_min + (mel_max - mel_min) * (float)m / (AUDIO_N_MELS + 1);
        const float32_t mel_c = mel_min + (mel_max - mel_min) * (float)(m + 1) / (AUDIO_N_MELS + 1);
        const float32_t mel_r = mel_min + (mel_max - mel_min) * (float)(m + 2) / (AUDIO_N_MELS + 1);

        const float32_t hz_l = 700.0f * (powf(10.0f, mel_l / 2595.0f) - 1.0f);
        const float32_t hz_c = 700.0f * (powf(10.0f, mel_c / 2595.0f) - 1.0f);
        const float32_t hz_r = 700.0f * (powf(10.0f, mel_r / 2595.0f) - 1.0f);

        float32_t acc = 0.0f;
        for (uint32_t k = 0; k < n_bins; k++) {
            const float32_t hz = (float32_t)k * bin_hz;
            if (hz <= hz_l || hz >= hz_r) {
                continue;
            }
            const float32_t w = (hz <= hz_c)
                ? (hz - hz_l) / (hz_c - hz_l + 1e-6f)
                : (hz_r - hz) / (hz_r - hz_c + 1e-6f);
            acc += w * pwr[k];
        }
        out[m] = log10f(acc + 1e-10f);
    }
}

/** Quantise log-mel features to the int8 domain the CNN was trained in. */
static void quantise(const float32_t *in, int8_t *out)
{
    /* Training-time statistics: features were normalised to roughly
     * [-5, +2] before quantisation with scale 0.05 and zero point -64. */
    const float32_t scale = 0.05f;
    const int32_t zero_point = -64;

    for (uint32_t i = 0; i < AUDIO_N_MELS; i++) {
        int32_t q = (int32_t)lrintf(in[i] / scale) + zero_point;
        if (q > 127) q = 127;
        if (q < -128) q = -128;
        out[i] = (int8_t)q;
    }
}

/* ── Direction of arrival ────────────────────────────────────────────── */

/**
 * GCC-PHAT time delay between two mic signals.
 *
 * Plain cross-correlation is dominated by whichever frequencies happen to
 * carry the most energy, which in a concourse is HVAC rumble. PHAT weighting
 * divides out the magnitude and keeps only phase, so every frequency
 * contributes equally to locating the peak. That is what makes it work in
 * reverberant indoor spaces where plain GCC does not.
 *
 * @return delay in samples, positive when @p a leads @p b.
 */
static float32_t gcc_phat(const float32_t *a, const float32_t *b)
{
    static float32_t fa[AUDIO_FRAME_SAMPLES];
    static float32_t fb[AUDIO_FRAME_SAMPLES];
    static float32_t cross[AUDIO_FRAME_SAMPLES];
    static float32_t corr[AUDIO_FRAME_SAMPLES];

    memcpy(fa, a, sizeof(fa));
    memcpy(fb, b, sizeof(fb));

    arm_rfft_fast_f32(&fft, fa, cross, 0);
    memcpy(fa, cross, sizeof(fa));
    arm_rfft_fast_f32(&fft, fb, cross, 0);
    memcpy(fb, cross, sizeof(fb));

    /* Conjugate product, normalised by magnitude (the PHAT weighting). */
    for (uint32_t k = 0; k < AUDIO_FRAME_SAMPLES / 2; k++) {
        const float32_t ar = fa[2 * k], ai = fa[2 * k + 1];
        const float32_t br = fb[2 * k], bi = fb[2 * k + 1];

        const float32_t re = ar * br + ai * bi;
        const float32_t im = ai * br - ar * bi;
        const float32_t mag = sqrtf(re * re + im * im) + 1e-9f;

        cross[2 * k]     = re / mag;
        cross[2 * k + 1] = im / mag;
    }

    arm_rfft_fast_f32(&fft, cross, corr, 1);

    /* Search only the physically possible lag range. At 60 mm spacing the
     * maximum delay is ~2.8 samples, so anything beyond +/-4 is noise or a
     * reflection and must not be allowed to win the peak. */
    const int32_t max_lag = 4;
    int32_t best = 0;
    float32_t best_val = -1e30f;

    for (int32_t lag = -max_lag; lag <= max_lag; lag++) {
        const int32_t idx = (lag < 0) ? (int32_t)AUDIO_FRAME_SAMPLES + lag : lag;
        if (corr[idx] > best_val) {
            best_val = corr[idx];
            best = lag;
        }
    }

    /* Parabolic interpolation around the peak. Without this the bearing
     * quantises to ~20 degree steps, which is too coarse to slew a PTZ. */
    const int32_t im1 = ((best - 1) < 0) ? (int32_t)AUDIO_FRAME_SAMPLES + best - 1 : best - 1;
    const int32_t ip1 = ((best + 1) < 0) ? (int32_t)AUDIO_FRAME_SAMPLES + best + 1 : best + 1;

    const float32_t y0 = corr[im1];
    const float32_t y1 = corr[best < 0 ? (int32_t)AUDIO_FRAME_SAMPLES + best : best];
    const float32_t y2 = corr[ip1];
    const float32_t denom = y0 - 2.0f * y1 + y2;

    float32_t offset = 0.0f;
    if (fabsf(denom) > 1e-9f) {
        offset = 0.5f * (y0 - y2) / denom;
        if (offset > 1.0f || offset < -1.0f) {
            offset = 0.0f;   /* interpolation diverged; trust the integer peak */
        }
    }
    return (float32_t)best + offset;
}

/**
 * Bearing from the two orthogonal mic pairs of the square array.
 *
 * Mics are laid out
 *      0 --- 1        x axis: 0->1
 *      |     |        y axis: 0->2
 *      2 --- 3
 *
 * The delay on each axis gives one direction cosine; atan2 of the pair
 * gives the bearing. Returns -1 when the source is too far off-axis for the
 * geometry to resolve.
 */
static int16_t estimate_bearing(uint8_t half)
{
    static float32_t ch[MIC_COUNT][AUDIO_FRAME_SAMPLES];

    for (uint8_t m = 0; m < MIC_COUNT; m++) {
        load_channel(m, half, ch[m]);
    }

    const float32_t tau_x = gcc_phat(ch[0], ch[1]);
    const float32_t tau_y = gcc_phat(ch[0], ch[2]);

    /* Delay in samples -> path difference in metres -> direction cosine. */
    const float32_t per_sample_m = SPEED_OF_SOUND_MPS / (float32_t)AUDIO_SAMPLE_RATE_HZ;
    float32_t cx = (tau_x * per_sample_m) / MIC_SPACING_M;
    float32_t cy = (tau_y * per_sample_m) / MIC_SPACING_M;

    /* A direction cosine outside [-1, 1] means the delays are inconsistent
     * with any real direction — usually a strong reflection. */
    if (fabsf(cx) > 1.2f || fabsf(cy) > 1.2f) {
        return -1;
    }
    if (cx > 1.0f) cx = 1.0f;
    if (cx < -1.0f) cx = -1.0f;
    if (cy > 1.0f) cy = 1.0f;
    if (cy < -1.0f) cy = -1.0f;

    float32_t deg = atan2f(cx, cy) * 180.0f / PI;
    if (deg < 0.0f) {
        deg += 360.0f;
    }
    return (int16_t)lrintf(deg);
}

/* ── Frame processing ────────────────────────────────────────────────── */

static void process_frame(uint8_t half)
{
    load_channel(0, half, frame);

    const float32_t spl = compute_spl(frame, AUDIO_FRAME_SAMPLES);

    arm_mult_f32(frame, hann, windowed, AUDIO_FRAME_SAMPLES);
    arm_rfft_fast_f32(&fft, windowed, fft_out, 0);

    /* Power spectrum. arm_rfft_fast_f32 packs DC and Nyquist into bins 0
     * and 1 of the output, which is easy to get wrong. */
    power[0] = fft_out[0] * fft_out[0];
    power[AUDIO_FRAME_SAMPLES / 2] = fft_out[1] * fft_out[1];
    for (uint32_t k = 1; k < AUDIO_FRAME_SAMPLES / 2; k++) {
        const float32_t re = fft_out[2 * k];
        const float32_t im = fft_out[2 * k + 1];
        power[k] = re * re + im * im;
    }

    log_mel(power, mel_bands);

    int8_t features[AUDIO_N_MELS];
    quantise(mel_bands, features);

    float confidence = 0.0f;
    const acoustic_class_t cls =
        (acoustic_class_t)netra_cnn_infer(features, &confidence);

    if (cls == ACOUSTIC_AMBIENT || confidence < AUDIO_CONF_THRESHOLD) {
        pending_count = 0;
        pending_class = ACOUSTIC_AMBIENT;
        return;
    }

    if (cls == pending_class) {
        pending_count++;
    } else {
        pending_class = cls;
        pending_count = 1;
    }

    if (pending_count < AUDIO_CONFIRM_FRAMES) {
        return;
    }

    const uint32_t now = (uint32_t)(xTaskGetTickCount() * portTICK_PERIOD_MS);
    if (now - last_report_ms[cls] < AUDIO_REPORT_HOLDOFF_MS) {
        return;   /* still inside the holdoff for this class */
    }
    last_report_ms[cls] = now;
    pending_count = 0;

    last_event.cls         = cls;
    last_event.confidence  = confidence;
    last_event.spl_db      = spl;
    last_event.bearing_deg = estimate_bearing(half);
    last_event.seq         = ++event_seq;
    last_event.tick_ms     = now;
    have_event = true;
}

/* ── Public API ──────────────────────────────────────────────────────── */

bool netra_audio_init(void)
{
    build_hann();
    memset(dc_x1, 0, sizeof(dc_x1));
    memset(dc_y1, 0, sizeof(dc_y1));
    memset(last_report_ms, 0, sizeof(last_report_ms));
    have_event = false;
    event_seq = 0;

    if (arm_rfft_fast_init_f32(&fft, AUDIO_FRAME_SAMPLES) != ARM_MATH_SUCCESS) {
        return false;
    }

    /* DFSDM + DMA bring-up lives in netra_hal.c so this file stays testable
     * off-target against recorded WAV input. */
    extern bool netra_hal_dfsdm_start(int32_t *buffers, uint32_t per_channel);
    return netra_hal_dfsdm_start(&dma_buffer[0][0], AUDIO_FRAME_SAMPLES * 2);
}

void netra_audio_on_half_complete(void) { ready_half = 1; }
void netra_audio_on_full_complete(void) { ready_half = 2; }

void netra_audio_task(void *argument)
{
    (void)argument;

    for (;;) {
        if (ready_half != 0) {
            const uint8_t half = ready_half;
            ready_half = 0;
            process_frame(half);
        } else {
            /* One tick is 1 ms; a frame arrives every 32 ms, so this costs
             * at most one wasted wakeup per frame. */
            vTaskDelay(pdMS_TO_TICKS(1));
        }
    }
}

bool netra_audio_last_event(acoustic_event_t *out)
{
    if (!have_event || out == NULL) {
        return false;
    }
    *out = last_event;
    return true;
}
