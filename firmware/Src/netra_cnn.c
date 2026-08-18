/**
 * @file  netra_cnn.c
 * @brief Acoustic event classifier — int8 1D-CNN over log-mel features.
 *
 * Architecture (trained offline, see tools/train_acoustic.py):
 *
 *   input   32 log-mel bands, int8
 *   conv1d  16 filters, kernel 5, stride 1, ReLU   → 16 × 28
 *   maxpool kernel 2                               → 16 × 14
 *   conv1d  32 filters, kernel 3, stride 1, ReLU   → 32 × 12
 *   maxpool kernel 2                               → 32 ×  6
 *   dense   64, ReLU
 *   dense   4  (ambient, scream, glass, impact)
 *   softmax
 *
 * ~14k parameters, ~12 KB of flash for weights, ~4 KB arena. Runs in
 * roughly 2.1 ms at 80 MHz with CMSIS-NN, well inside the 32 ms frame.
 *
 * ─────────────────────────────────────────────────────────────────────
 * IMPORTANT: the weight tables below are placeholders.
 *
 * A model trained on the target site's own audio is the difference between
 * a useful detector and a nuisance alarm generator. Room acoustics, HVAC
 * signature and crowd noise vary enormously between a metro concourse and
 * a temple corridor. Ship this only after running tools/train_acoustic.py
 * on site-recorded data and regenerating this file.
 *
 * Until then `netra_cnn_infer()` returns ACOUSTIC_AMBIENT with zero
 * confidence, so the pipeline runs end to end and reports nothing rather
 * than reporting noise.
 * ─────────────────────────────────────────────────────────────────────
 */

#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#include "netra_config.h"

/* Set to 1 by tools/train_acoustic.py when it writes real weights. */
#define NETRA_CNN_WEIGHTS_TRAINED 0

#if NETRA_CNN_WEIGHTS_TRAINED
#include "arm_nnfunctions.h"
#include "netra_cnn_weights.h"   /* generated — not in source control */

static int8_t buf_a[16 * 28];
static int8_t buf_b[32 * 12];
static int8_t dense_in[32 * 6];
static int8_t dense_hidden[64];
static int8_t logits[AUDIO_N_CLASSES];

/**
 * Softmax over int8 logits, returning the winning class and its probability.
 *
 * Done in float rather than the CMSIS fixed-point softmax because we need a
 * calibrated probability to compare against AUDIO_CONF_THRESHOLD, and four
 * classes is not enough work to justify the fixed-point version.
 */
static uint8_t argmax_softmax(const int8_t *values, float *confidence)
{
    float exps[AUDIO_N_CLASSES];
    float sum = 0.0f;

    int8_t peak = values[0];
    for (uint8_t i = 1; i < AUDIO_N_CLASSES; i++) {
        if (values[i] > peak) {
            peak = values[i];
        }
    }

    /* Subtract the peak before exponentiating — otherwise a large logit
     * overflows to infinity and every probability becomes NaN. */
    for (uint8_t i = 0; i < AUDIO_N_CLASSES; i++) {
        exps[i] = expf(((float)values[i] - (float)peak) * NETRA_CNN_LOGIT_SCALE);
        sum += exps[i];
    }

    uint8_t best = 0;
    for (uint8_t i = 1; i < AUDIO_N_CLASSES; i++) {
        if (exps[i] > exps[best]) {
            best = i;
        }
    }

    *confidence = exps[best] / sum;
    return best;
}

int8_t netra_cnn_infer(const int8_t *features, float *confidence)
{
    arm_convolve_1d_s8(&conv1_ctx, &conv1_params, &conv1_quant,
                       &conv1_in_dims, features,
                       &conv1_filter_dims, conv1_weights,
                       &conv1_bias_dims, conv1_bias,
                       &conv1_out_dims, buf_a);

    arm_max_pool_s8(&pool_ctx, &pool1_params, &pool1_in_dims, buf_a,
                    &pool1_filter_dims, &pool1_out_dims, buf_a);

    arm_convolve_1d_s8(&conv2_ctx, &conv2_params, &conv2_quant,
                       &conv2_in_dims, buf_a,
                       &conv2_filter_dims, conv2_weights,
                       &conv2_bias_dims, conv2_bias,
                       &conv2_out_dims, buf_b);

    arm_max_pool_s8(&pool_ctx, &pool2_params, &pool2_in_dims, buf_b,
                    &pool2_filter_dims, &pool2_out_dims, dense_in);

    arm_fully_connected_s8(&fc_ctx, &fc1_params, &fc1_quant,
                           &fc1_in_dims, dense_in,
                           &fc1_filter_dims, fc1_weights,
                           &fc1_bias_dims, fc1_bias,
                           &fc1_out_dims, dense_hidden);

    arm_fully_connected_s8(&fc_ctx, &fc2_params, &fc2_quant,
                           &fc2_in_dims, dense_hidden,
                           &fc2_filter_dims, fc2_weights,
                           &fc2_bias_dims, fc2_bias,
                           &fc2_out_dims, logits);

    return (int8_t)argmax_softmax(logits, confidence);
}

#else  /* untrained */

int8_t netra_cnn_infer(const int8_t *features, float *confidence)
{
    (void)features;

    /* No trained weights on this build. Report ambient with zero confidence
     * so the caller's threshold test rejects it and nothing is ever
     * escalated. The rest of the audio chain — DFSDM, FFT, mel, GCC-PHAT —
     * still runs, so bring-up and bearing tests work without a model. */
    *confidence = 0.0f;
    return 0;   /* ACOUSTIC_AMBIENT */
}

#endif /* NETRA_CNN_WEIGHTS_TRAINED */

/**
 * Is a trained model present?
 * Exposed so the health telemetry can tell the command tier that acoustic
 * classification is inert, rather than letting it look like a quiet site.
 */
bool netra_cnn_trained(void)
{
    return NETRA_CNN_WEIGHTS_TRAINED != 0;
}
