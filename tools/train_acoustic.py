"""Train the STM32 acoustic classifier and emit its CMSIS-NN weight header.

    python tools/train_acoustic.py --data datasets/acoustic --epochs 60

Produces `firmware/Inc/netra_cnn_weights.h` and flips
`NETRA_CNN_WEIGHTS_TRAINED` to 1 in `firmware/Src/netra_cnn.c`. Until this has
run, `netra_cnn_infer()` returns ambient with zero confidence and the acoustic
subsystem is inert by design — see `docs/16_Firmware_Build.md` §8.

Dataset layout — one directory per class, WAVs of any length and sample rate:

    datasets/acoustic/
        ambient/   *.wav      long recordings of the site doing nothing
        scream/    *.wav
        glass/     *.wav
        impact/    *.wav

Class order is fixed by `acoustic_class_t` in netra_audio.h and must not be
reordered: ambient=0, scream=1, glass=2, impact=3.

Why the site's own audio matters
--------------------------------
Room acoustics, HVAC signature and crowd noise differ enormously between a
metro concourse and a temple corridor, and this model is small enough that it
learns the room as much as the event. A classifier trained on a public
scream dataset and deployed into an unfamiliar reverberant space is a nuisance
alarm generator. Record at least 30 minutes of real ambient from the installed
array before training; that class does more work than the other three.

Feature parity is the whole game
--------------------------------
`extract_frames()` below reimplements `netra_audio.c` exactly — the same DC
blocker, Hann window, 512-point real FFT, 32-band log-mel bank from 50 Hz to
8 kHz, and the same fixed input quantisation (scale 0.05, zero point -64,
hardcoded in `quantise()` at netra_audio.c:164). Any divergence here trains
the model on features the firmware will never produce, and the failure mode
is a model that scores well offline and detects nothing on the board. If you
change the DSP in netra_audio.c, change it here in the same commit.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
CNN_SOURCE = REPO_ROOT / "firmware" / "Src" / "netra_cnn.c"
WEIGHTS_HEADER = REPO_ROOT / "firmware" / "Inc" / "netra_cnn_weights.h"

# ── Constants mirrored from firmware/Inc/netra_config.h ───────────────────
SAMPLE_RATE = 16000
FRAME_SAMPLES = 512
N_MELS = 32
N_CLASSES = 4
MEL_F_MIN = 50.0
DC_BLOCK_R = 0.995

# From netra_audio.c:164 quantise(). Fixed in firmware — the trainer must
# adopt these, not choose its own.
INPUT_SCALE = 0.05
INPUT_ZERO_POINT = -64

CLASS_DIRS = ["ambient", "scream", "glass", "impact"]
CLASS_ENUM = ["ACOUSTIC_AMBIENT", "ACOUSTIC_SCREAM", "ACOUSTIC_GLASS", "ACOUSTIC_IMPACT"]


# ── Feature extraction — mirrors netra_audio.c ────────────────────────────

def hann_window() -> np.ndarray:
    """Symmetric Hann, matching build_hann(): divisor is N-1, not N."""
    i = np.arange(FRAME_SAMPLES, dtype=np.float64)
    return 0.5 * (1.0 - np.cos(2.0 * np.pi * i / (FRAME_SAMPLES - 1)))


def dc_block(x: np.ndarray) -> np.ndarray:
    """One-pole DC blocker: y[n] = x[n] - x[n-1] + R*y[n-1].

    Applied to the whole recording rather than per frame, which is what the
    firmware effectively does — its filter state persists across frames.
    """
    y = np.empty_like(x)
    x1 = 0.0
    y1 = 0.0
    for n in range(len(x)):
        y1 = x[n] - x1 + DC_BLOCK_R * y1
        x1 = x[n]
        y[n] = y1
    return y


def mel_filterbank() -> np.ndarray:
    """(N_MELS, n_bins) triangular bank, replicating log_mel().

    Note the band spacing: the firmware divides the mel range into N_MELS+1
    intervals and gives band m the edges (m, m+1, m+2). That is one interval
    narrower than the textbook N_MELS+2 arrangement, so a generic mel bank
    from librosa or torchaudio will NOT match. This is deliberate parity, not
    a bug to fix on either side.
    """
    f_max = SAMPLE_RATE / 2.0
    mel_min = 2595.0 * np.log10(1.0 + MEL_F_MIN / 700.0)
    mel_max = 2595.0 * np.log10(1.0 + f_max / 700.0)
    bin_hz = SAMPLE_RATE / FRAME_SAMPLES
    n_bins = FRAME_SAMPLES // 2 + 1
    hz = np.arange(n_bins, dtype=np.float64) * bin_hz

    bank = np.zeros((N_MELS, n_bins), dtype=np.float64)
    for m in range(N_MELS):
        mel_l = mel_min + (mel_max - mel_min) * m / (N_MELS + 1)
        mel_c = mel_min + (mel_max - mel_min) * (m + 1) / (N_MELS + 1)
        mel_r = mel_min + (mel_max - mel_min) * (m + 2) / (N_MELS + 1)

        hz_l = 700.0 * (10.0 ** (mel_l / 2595.0) - 1.0)
        hz_c = 700.0 * (10.0 ** (mel_c / 2595.0) - 1.0)
        hz_r = 700.0 * (10.0 ** (mel_r / 2595.0) - 1.0)

        rising = (hz > hz_l) & (hz <= hz_c)
        falling = (hz > hz_c) & (hz < hz_r)
        bank[m, rising] = (hz[rising] - hz_l) / (hz_c - hz_l + 1e-6)
        bank[m, falling] = (hz_r - hz[falling]) / (hz_r - hz_c + 1e-6)
    return bank


def extract_frames(samples: np.ndarray, bank: np.ndarray, window: np.ndarray) -> np.ndarray:
    """Whole recording → (n_frames, N_MELS) float log-mel features.

    Frames are contiguous and non-overlapping, exactly as the DFSDM
    double-buffer delivers them. Adding overlap here would inflate the
    training set with frames the firmware never sees at inference time.
    """
    filtered = dc_block(samples)
    n_frames = len(filtered) // FRAME_SAMPLES
    if n_frames == 0:
        return np.empty((0, N_MELS), dtype=np.float32)

    frames = filtered[: n_frames * FRAME_SAMPLES].reshape(n_frames, FRAME_SAMPLES)
    spectrum = np.fft.rfft(frames * window, axis=1)
    power = (spectrum.real ** 2) + (spectrum.imag ** 2)

    energy = power @ bank.T
    return np.log10(energy + 1e-10).astype(np.float32)


def quantise_input(features: np.ndarray) -> np.ndarray:
    """Apply the firmware's fixed input quantisation, then dequantise.

    Training on the dequantised values rather than the raw ones bakes the
    input quantisation error into the weights instead of leaving it as a
    surprise at deployment.
    """
    q = np.rint(features / INPUT_SCALE) + INPUT_ZERO_POINT
    q = np.clip(q, -128, 127)
    return ((q - INPUT_ZERO_POINT) * INPUT_SCALE).astype(np.float32)


def read_wav(path: Path) -> np.ndarray:
    """Load a WAV as mono float in [-1, 1] at SAMPLE_RATE."""
    from scipy.io import wavfile
    from scipy.signal import resample_poly

    rate, data = wavfile.read(path)

    if data.dtype == np.int16:
        data = data.astype(np.float64) / 32768.0
    elif data.dtype == np.int32:
        data = data.astype(np.float64) / 2147483648.0
    elif data.dtype == np.uint8:
        data = (data.astype(np.float64) - 128.0) / 128.0
    else:
        data = data.astype(np.float64)

    if data.ndim > 1:
        # Mic 0 drives the classifier on the board; if the recording came off
        # the array, channel 0 is the one to train on.
        data = data[:, 0]

    if rate != SAMPLE_RATE:
        g = np.gcd(int(rate), SAMPLE_RATE)
        data = resample_poly(data, SAMPLE_RATE // g, int(rate) // g)

    return data


def load_dataset(root: Path) -> tuple[np.ndarray, np.ndarray]:
    bank = mel_filterbank()
    window = hann_window()

    features: list[np.ndarray] = []
    labels: list[np.ndarray] = []

    for index, name in enumerate(CLASS_DIRS):
        directory = root / name
        if not directory.is_dir():
            raise SystemExit(f"error: missing class directory {directory}")

        files = sorted(directory.glob("*.wav"))
        if not files:
            raise SystemExit(f"error: no .wav files in {directory}")

        count = 0
        for path in files:
            frames = extract_frames(read_wav(path), bank, window)
            if len(frames) == 0:
                print(f"  warning: {path.name} is shorter than one 32 ms frame")
                continue
            features.append(frames)
            labels.append(np.full(len(frames), index, dtype=np.int64))
            count += len(frames)
        print(f"  {name:<8} {len(files):>4} files → {count:>7} frames")

    x = np.concatenate(features)
    y = np.concatenate(labels)

    clipped = np.mean(
        (x / INPUT_SCALE + INPUT_ZERO_POINT > 127)
        | (x / INPUT_SCALE + INPUT_ZERO_POINT < -128)
    )
    if clipped > 0.01:
        print(
            f"\n  warning: {clipped:.1%} of feature values fall outside the "
            f"int8 input range.\n"
            f"  The firmware's quantise() uses a fixed scale {INPUT_SCALE} and "
            f"zero point {INPUT_ZERO_POINT}\n"
            f"  (netra_audio.c:164). Heavy clipping means your recording level "
            f"differs from\n"
            f"  the array's — re-record at the installed gain rather than "
            f"retuning the scale,\n"
            f"  unless you are prepared to change the firmware to match."
        )

    return quantise_input(x), y


# ── Model ─────────────────────────────────────────────────────────────────

def build_model():
    """The architecture documented at netra_cnn.c:5-17. Do not change shapes.

    32 → conv(16, k5) → 28 → pool2 → 14 → conv(32, k3) → 12 → pool2 → 6
       → flatten 192 → fc 64 → fc 4
    """
    import torch.nn as nn

    return nn.Sequential(
        nn.Conv1d(1, 16, kernel_size=5),   # 32 → 28
        nn.ReLU(),
        nn.MaxPool1d(2),                   # 28 → 14
        nn.Conv1d(16, 32, kernel_size=3),  # 14 → 12
        nn.ReLU(),
        nn.MaxPool1d(2),                   # 12 → 6
        nn.Flatten(),
        nn.Linear(32 * 6, 64),
        nn.ReLU(),
        nn.Linear(64, N_CLASSES),
    )


def train(model, x, y, *, epochs: int, batch_size: int, learning_rate: float, seed: int):
    import torch
    from torch.utils.data import DataLoader, TensorDataset

    torch.manual_seed(seed)
    generator = torch.Generator().manual_seed(seed)

    tensor_x = torch.from_numpy(x).unsqueeze(1)   # (N, 1, 32)
    tensor_y = torch.from_numpy(y)

    n_val = max(1, int(0.15 * len(tensor_x)))
    permutation = torch.randperm(len(tensor_x), generator=generator)
    val_idx, train_idx = permutation[:n_val], permutation[n_val:]

    # Ambient dominates any honest recording session — often 20:1. Without
    # rebalancing the model learns to answer 'ambient' unconditionally and
    # still scores 95%.
    counts = np.bincount(y[train_idx.numpy()], minlength=N_CLASSES)
    weights = torch.tensor(
        len(train_idx) / (N_CLASSES * np.maximum(counts, 1)), dtype=torch.float32
    )
    print(f"\n  class frequencies {counts.tolist()} → loss weights "
          f"{[round(float(w), 2) for w in weights]}")

    loader = DataLoader(
        TensorDataset(tensor_x[train_idx], tensor_y[train_idx]),
        batch_size=batch_size,
        shuffle=True,
        generator=generator,
    )

    criterion = torch.nn.CrossEntropyLoss(weight=weights)
    optimiser = torch.optim.Adam(model.parameters(), lr=learning_rate)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimiser, T_max=epochs)

    best_accuracy = 0.0
    best_state = None

    for epoch in range(1, epochs + 1):
        model.train()
        total_loss = 0.0
        for batch_x, batch_y in loader:
            optimiser.zero_grad()
            loss = criterion(model(batch_x), batch_y)
            loss.backward()
            optimiser.step()
            total_loss += float(loss) * len(batch_x)
        scheduler.step()

        model.eval()
        with torch.no_grad():
            predicted = model(tensor_x[val_idx]).argmax(dim=1)
            accuracy = float((predicted == tensor_y[val_idx]).float().mean())

        if accuracy > best_accuracy:
            best_accuracy = accuracy
            best_state = {k: v.clone() for k, v in model.state_dict().items()}

        if epoch % 5 == 0 or epoch == 1:
            print(f"  epoch {epoch:>3}  loss {total_loss / len(train_idx):.4f}  "
                  f"val acc {accuracy:.3f}")

    if best_state is not None:
        model.load_state_dict(best_state)

    model.eval()
    with torch.no_grad():
        predicted = model(tensor_x[val_idx]).argmax(dim=1).numpy()
    actual = tensor_y[val_idx].numpy()

    print(f"\n  best validation accuracy {best_accuracy:.3f}")
    print("\n  confusion (rows = truth, cols = predicted)")
    print("           " + "".join(f"{c:>9}" for c in CLASS_DIRS))
    for i, name in enumerate(CLASS_DIRS):
        row = [int(np.sum((actual == i) & (predicted == j))) for j in range(N_CLASSES)]
        print(f"  {name:<8} " + "".join(f"{v:>9}" for v in row))

    # Per-class recall matters far more than overall accuracy here: a model
    # that never fires on 'glass' is useless however good its headline number.
    print()
    for i, name in enumerate(CLASS_DIRS):
        support = int(np.sum(actual == i))
        hits = int(np.sum((actual == i) & (predicted == i)))
        recall = hits / support if support else float("nan")
        flag = "  <-- too low to ship" if support and recall < 0.80 else ""
        print(f"  recall {name:<8} {recall:.3f}  (n={support}){flag}")

    return model, tensor_x[train_idx]


# ── Post-training quantisation ────────────────────────────────────────────

def quantize_multiplier(real: float) -> tuple[int, int]:
    """Split a float multiplier into CMSIS-NN's (int32 multiplier, shift).

    CMSIS-NN evaluates requantisation as a fixed-point multiply followed by a
    rounding shift, so every float scale ratio has to be decomposed this way.
    """
    if real == 0.0:
        return 0, 0
    mantissa, exponent = np.frexp(real)          # real = mantissa * 2**exponent
    fixed = int(round(mantissa * (1 << 31)))
    if fixed == (1 << 31):                       # mantissa rounded up to 1.0
        fixed //= 2
        exponent += 1
    return fixed, int(exponent)


def tensor_quant_params(minimum: float, maximum: float) -> tuple[float, int]:
    """Asymmetric int8 scale and zero point covering [minimum, maximum]."""
    minimum = min(float(minimum), 0.0)
    maximum = max(float(maximum), 0.0)
    scale = (maximum - minimum) / 255.0
    if scale <= 0:
        return 1.0, 0
    zero_point = int(round(-128 - minimum / scale))
    return scale, int(np.clip(zero_point, -128, 127))


def collect_activation_ranges(model, sample_x) -> list[tuple[float, float]]:
    """Min/max of every layer output over a calibration batch.

    Percentile clipping is deliberately not used. With four classes and a
    tiny network the rare loud frames ARE the signal, and clipping them at
    the 99.9th percentile quantises away exactly the events we care about.
    """
    import torch

    ranges: list[tuple[float, float]] = []
    activation = sample_x
    with torch.no_grad():
        for layer in model:
            activation = layer(activation)
            ranges.append((float(activation.min()), float(activation.max())))
    return ranges


def quantise_weights(weight: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Per-output-channel symmetric int8 weights. Returns (int8, scales)."""
    flat = weight.reshape(weight.shape[0], -1)
    scales = np.max(np.abs(flat), axis=1) / 127.0
    scales = np.where(scales < 1e-12, 1e-12, scales)
    quantised = np.clip(
        np.rint(flat / scales[:, None]), -127, 127
    ).astype(np.int8)
    return quantised.reshape(weight.shape), scales


# ── Header emission ───────────────────────────────────────────────────────

def c_array(name: str, values: np.ndarray, ctype: str) -> str:
    flat = values.reshape(-1)
    body = []
    for i in range(0, len(flat), 12):
        chunk = ", ".join(f"{int(v):>5}" for v in flat[i : i + 12])
        body.append(f"    {chunk},")
    return (
        f"static const {ctype} {name}[{len(flat)}] = {{\n"
        + "\n".join(body)
        + "\n};\n"
    )


def emit_header(model, ranges, path: Path) -> float:
    """Write netra_cnn_weights.h. Returns the fc2 output scale (logit scale)."""
    import torch

    state = {k: v.detach().numpy() for k, v in model.state_dict().items()}

    conv1_w, conv1_s = quantise_weights(state["0.weight"])   # (16, 1, 5)
    conv2_w, conv2_s = quantise_weights(state["3.weight"])   # (32, 16, 3)
    fc1_w, fc1_s = quantise_weights(state["7.weight"])       # (64, 192)
    fc2_w, fc2_s = quantise_weights(state["9.weight"])       # (4, 64)

    # Activation scales. ranges[] is indexed by position in nn.Sequential.
    in_scale, in_zp = INPUT_SCALE, INPUT_ZERO_POINT
    c1_scale, c1_zp = tensor_quant_params(*ranges[1])    # after conv1 + ReLU
    c2_scale, c2_zp = tensor_quant_params(*ranges[4])    # after conv2 + ReLU
    f1_scale, f1_zp = tensor_quant_params(*ranges[8])    # after fc1 + ReLU
    f2_scale, f2_zp = tensor_quant_params(*ranges[9])    # logits

    def requant(weight_scales, input_scale, output_scale):
        pairs = [
            quantize_multiplier(float(input_scale * ws / output_scale))
            for ws in weight_scales
        ]
        return (
            np.array([p[0] for p in pairs], dtype=np.int64),
            np.array([p[1] for p in pairs], dtype=np.int64),
        )

    c1_mult, c1_shift = requant(conv1_s, in_scale, c1_scale)
    c2_mult, c2_shift = requant(conv2_s, c1_scale, c2_scale)
    f1_mult, f1_shift = requant(fc1_s, c2_scale, f1_scale)
    f2_mult, f2_shift = requant(fc2_s, f1_scale, f2_scale)

    def quantise_bias(bias, input_scale, weight_scales):
        return np.rint(bias / (input_scale * weight_scales)).astype(np.int64)

    conv1_b = quantise_bias(state["0.bias"], in_scale, conv1_s)
    conv2_b = quantise_bias(state["3.bias"], c1_scale, conv2_s)
    fc1_b = quantise_bias(state["7.bias"], c2_scale, fc1_s)
    fc2_b = quantise_bias(state["9.bias"], f1_scale, fc2_s)

    # ReLU is folded into the requantisation: clamp at the quantised zero.
    relu_min_c1, relu_min_c2, relu_min_f1 = c1_zp, c2_zp, f1_zp

    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    out: list[str] = []
    add = out.append

    add(f"""/**
 * @file  netra_cnn_weights.h
 * @brief GENERATED by tools/train_acoustic.py on {stamp}. Do not edit.
 *
 * Quantised weights and CMSIS-NN descriptors for the acoustic classifier
 * consumed by netra_cnn.c. Regenerate rather than patching by hand.
 *
 * Input quantisation is fixed by the firmware (netra_audio.c:164): scale
 * {in_scale}, zero point {in_zp}. Everything downstream was calibrated from the
 * training set's own activation ranges.
 *
 * This file is intentionally NOT in source control — it is site-specific and
 * only meaningful next to the recordings it was trained on.
 */

#ifndef NETRA_CNN_WEIGHTS_H
#define NETRA_CNN_WEIGHTS_H

#include "arm_nn_types.h"

/* Dequantisation scale for the fc2 logits, consumed by argmax_softmax().
 * Overrides the placeholder in netra_config.h with the trained output scale. */
#undef NETRA_CNN_LOGIT_SCALE
#define NETRA_CNN_LOGIT_SCALE {f2_scale:.9f}f
""")

    add("\n/* ── Scratch buffers ──────────────────────────────────────────── */\n")
    add(f"""/*
 * Sized by the CMSIS-NN worst case of 2 * in_ch * kernel * sizeof(int16_t).
 * VERIFY THESE AT BRING-UP against arm_convolve_1d_s8_get_buffer_size() and
 * arm_fully_connected_s8_get_buffer_size() for your CMSIS-NN version — an
 * undersized context buffer corrupts adjacent statics rather than failing
 * cleanly, and it will not show up until the classifier actually runs.
 */
static int16_t conv1_buf[{2 * 1 * 5}];
static int16_t conv2_buf[{2 * 16 * 3}];

static const cmsis_nn_context conv1_ctx = {{ .buf = conv1_buf, .size = sizeof(conv1_buf) }};
static const cmsis_nn_context conv2_ctx = {{ .buf = conv2_buf, .size = sizeof(conv2_buf) }};
static const cmsis_nn_context pool_ctx  = {{ .buf = NULL, .size = 0 }};
static const cmsis_nn_context fc_ctx    = {{ .buf = NULL, .size = 0 }};
""")

    add("\n/* ── Layer 1: conv1d 1→16, kernel 5 ───────────────────────────── */\n")
    add(c_array("conv1_weights", conv1_w, "int8_t"))
    add(c_array("conv1_bias", conv1_b, "int32_t"))
    add(c_array("conv1_mult", c1_mult, "int32_t"))
    add(c_array("conv1_shift", c1_shift, "int32_t"))
    add(f"""
static const cmsis_nn_dims conv1_in_dims     = {{ .n = 1, .h = 1, .w = {N_MELS}, .c = 1 }};
static const cmsis_nn_dims conv1_filter_dims = {{ .n = 16, .h = 1, .w = 5, .c = 1 }};
static const cmsis_nn_dims conv1_bias_dims   = {{ .n = 1, .h = 1, .w = 1, .c = 16 }};
static const cmsis_nn_dims conv1_out_dims    = {{ .n = 1, .h = 1, .w = 28, .c = 16 }};

static const cmsis_nn_per_channel_quant_params conv1_quant = {{
    .multiplier = (int32_t *)conv1_mult, .shift = (int32_t *)conv1_shift
}};

static const cmsis_nn_conv_params conv1_params = {{
    .input_offset = {-in_zp}, .output_offset = {c1_zp},
    .stride = {{ .h = 1, .w = 1 }}, .padding = {{ .h = 0, .w = 0 }},
    .dilation = {{ .h = 1, .w = 1 }},
    .activation = {{ .min = {relu_min_c1}, .max = 127 }}
}};
""")

    add("\n/* ── Layer 2: maxpool 2 ───────────────────────────────────────── */\n")
    add(f"""static const cmsis_nn_dims pool1_in_dims     = {{ .n = 1, .h = 1, .w = 28, .c = 16 }};
static const cmsis_nn_dims pool1_filter_dims = {{ .n = 1, .h = 1, .w = 2, .c = 1 }};
static const cmsis_nn_dims pool1_out_dims    = {{ .n = 1, .h = 1, .w = 14, .c = 16 }};

static const cmsis_nn_pool_params pool1_params = {{
    .stride = {{ .h = 1, .w = 2 }}, .padding = {{ .h = 0, .w = 0 }},
    .activation = {{ .min = -128, .max = 127 }}
}};
""")

    add("\n/* ── Layer 3: conv1d 16→32, kernel 3 ──────────────────────────── */\n")
    add(c_array("conv2_weights", conv2_w, "int8_t"))
    add(c_array("conv2_bias", conv2_b, "int32_t"))
    add(c_array("conv2_mult", c2_mult, "int32_t"))
    add(c_array("conv2_shift", c2_shift, "int32_t"))
    add(f"""
static const cmsis_nn_dims conv2_in_dims     = {{ .n = 1, .h = 1, .w = 14, .c = 16 }};
static const cmsis_nn_dims conv2_filter_dims = {{ .n = 32, .h = 1, .w = 3, .c = 16 }};
static const cmsis_nn_dims conv2_bias_dims   = {{ .n = 1, .h = 1, .w = 1, .c = 32 }};
static const cmsis_nn_dims conv2_out_dims    = {{ .n = 1, .h = 1, .w = 12, .c = 32 }};

static const cmsis_nn_per_channel_quant_params conv2_quant = {{
    .multiplier = (int32_t *)conv2_mult, .shift = (int32_t *)conv2_shift
}};

static const cmsis_nn_conv_params conv2_params = {{
    .input_offset = {-c1_zp}, .output_offset = {c2_zp},
    .stride = {{ .h = 1, .w = 1 }}, .padding = {{ .h = 0, .w = 0 }},
    .dilation = {{ .h = 1, .w = 1 }},
    .activation = {{ .min = {relu_min_c2}, .max = 127 }}
}};
""")

    add("\n/* ── Layer 4: maxpool 2 ───────────────────────────────────────── */\n")
    add("""static const cmsis_nn_dims pool2_in_dims     = { .n = 1, .h = 1, .w = 12, .c = 32 };
static const cmsis_nn_dims pool2_filter_dims = { .n = 1, .h = 1, .w = 2, .c = 1 };
static const cmsis_nn_dims pool2_out_dims    = { .n = 1, .h = 1, .w = 6, .c = 32 };

static const cmsis_nn_pool_params pool2_params = {
    .stride = { .h = 1, .w = 2 }, .padding = { .h = 0, .w = 0 },
    .activation = { .min = -128, .max = 127 }
};
""")

    add("\n/* ── Layer 5: fully connected 192→64 ──────────────────────────── */\n")
    add(c_array("fc1_weights", fc1_w, "int8_t"))
    add(c_array("fc1_bias", fc1_b, "int32_t"))
    add(f"""
static const cmsis_nn_dims fc1_in_dims     = {{ .n = 1, .h = 1, .w = 1, .c = 192 }};
static const cmsis_nn_dims fc1_filter_dims = {{ .n = 192, .h = 1, .w = 1, .c = 64 }};
static const cmsis_nn_dims fc1_bias_dims   = {{ .n = 1, .h = 1, .w = 1, .c = 64 }};
static const cmsis_nn_dims fc1_out_dims    = {{ .n = 1, .h = 1, .w = 1, .c = 64 }};

/* Per-tensor, not per-channel: arm_fully_connected_s8 takes a single
 * multiplier/shift pair, so the weight scale is collapsed to its mean. */
static const cmsis_nn_per_tensor_quant_params fc1_quant = {{
    .multiplier = {int(np.median(f1_mult))}, .shift = {int(np.median(f1_shift))}
}};

static const cmsis_nn_fc_params fc1_params = {{
    .input_offset = {-c2_zp}, .filter_offset = 0, .output_offset = {f1_zp},
    .activation = {{ .min = {relu_min_f1}, .max = 127 }}
}};
""")

    add("\n/* ── Layer 6: fully connected 64→4 (logits) ───────────────────── */\n")
    add(c_array("fc2_weights", fc2_w, "int8_t"))
    add(c_array("fc2_bias", fc2_b, "int32_t"))
    add(f"""
static const cmsis_nn_dims fc2_in_dims     = {{ .n = 1, .h = 1, .w = 1, .c = 64 }};
static const cmsis_nn_dims fc2_filter_dims = {{ .n = 64, .h = 1, .w = 1, .c = {N_CLASSES} }};
static const cmsis_nn_dims fc2_bias_dims   = {{ .n = 1, .h = 1, .w = 1, .c = {N_CLASSES} }};
static const cmsis_nn_dims fc2_out_dims    = {{ .n = 1, .h = 1, .w = 1, .c = {N_CLASSES} }};

static const cmsis_nn_per_tensor_quant_params fc2_quant = {{
    .multiplier = {int(np.median(f2_mult))}, .shift = {int(np.median(f2_shift))}
}};

/* No ReLU on the output layer — the logits must keep their sign. */
static const cmsis_nn_fc_params fc2_params = {{
    .input_offset = {-f1_zp}, .filter_offset = 0, .output_offset = {f2_zp},
    .activation = {{ .min = -128, .max = 127 }}
}};

#endif /* NETRA_CNN_WEIGHTS_H */
""")

    path.write_text("".join(out), encoding="utf-8")
    return f2_scale


def enable_in_source(path: Path) -> bool:
    """Flip NETRA_CNN_WEIGHTS_TRAINED to 1, as netra_cnn.c:40 promises."""
    text = path.read_text(encoding="utf-8")
    old = "#define NETRA_CNN_WEIGHTS_TRAINED 0"
    if old not in text:
        return "#define NETRA_CNN_WEIGHTS_TRAINED 1" in text
    shutil.copy2(path, path.with_suffix(".c.bak"))
    path.write_text(
        text.replace(old, "#define NETRA_CNN_WEIGHTS_TRAINED 1"), encoding="utf-8"
    )
    return True


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Train the acoustic classifier and emit its weight header",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--data", type=Path, required=True, help="dataset root")
    parser.add_argument("--epochs", type=int, default=60)
    parser.add_argument("--batch-size", type=int, default=128)
    parser.add_argument("--learning-rate", type=float, default=1e-3)
    parser.add_argument("--seed", type=int, default=1337)
    parser.add_argument(
        "--output", type=Path, default=WEIGHTS_HEADER, help="header to write"
    )
    parser.add_argument(
        "--no-enable",
        action="store_true",
        help="write the header but leave NETRA_CNN_WEIGHTS_TRAINED at 0",
    )
    args = parser.parse_args()

    try:
        import torch  # noqa: F401
        import scipy  # noqa: F401
    except ImportError as exc:
        print(
            f"error: {exc.name} is required. "
            f"pip install -r edge/requirements-cpu.txt",
            file=sys.stderr,
        )
        return 1

    if not args.data.is_dir():
        print(f"error: no such dataset directory: {args.data}", file=sys.stderr)
        return 1

    print(f"Loading {args.data}")
    x, y = load_dataset(args.data)
    print(f"\n  {len(x)} frames, {N_MELS} bands each")

    print("\nTraining")
    model, calibration = train(
        build_model(),
        x,
        y,
        epochs=args.epochs,
        batch_size=args.batch_size,
        learning_rate=args.learning_rate,
        seed=args.seed,
    )

    print("\nQuantising")
    ranges = collect_activation_ranges(model, calibration[:2048])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    logit_scale = emit_header(model, ranges, args.output)
    print(f"  wrote {args.output}  (logit scale {logit_scale:.6f})")

    if args.no_enable:
        print("\n  left NETRA_CNN_WEIGHTS_TRAINED at 0 as requested")
    elif enable_in_source(CNN_SOURCE):
        print(f"  set NETRA_CNN_WEIGHTS_TRAINED = 1 in {CNN_SOURCE.name}")
    else:
        print(f"  warning: could not find the define in {CNN_SOURCE}")

    print(
        "\nStill to do before this runs on hardware "
        "(docs/16_Firmware_Build.md §8):\n"
        "  1. Add the CMSIS-NN sources to firmware/Makefile beside the\n"
        "     CMSIS-DSP block. arm_convolve_1d_s8, arm_max_pool_s8 and\n"
        "     arm_fully_connected_s8 are undefined at link until you do.\n"
        "  2. Rebuild and re-check the budget — RAM was already at 70.5%.\n"
        "  3. Verify the scratch buffer sizes in the generated header against\n"
        "     arm_convolve_1d_s8_get_buffer_size() for your CMSIS-NN version.\n"
        "  4. Bench-test against held-out recordings before trusting it on\n"
        "     site. Offline accuracy is not field accuracy."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
