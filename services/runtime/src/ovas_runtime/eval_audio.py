"""Deterministic audio presets that degrade a mono PCM16 48 kHz line in known ways."""

from __future__ import annotations

import numpy as np

RATE: int = 48_000
INT16_MIN: int = -32768
INT16_MAX: int = 32767

PRESETS: tuple[str, ...] = ("clean", "noisy", "phone_band", "hesitant")


def to_samples(pcm48: bytes) -> np.ndarray:
    """Decode signed 16-bit little-endian PCM into float64 samples."""
    return np.frombuffer(pcm48, dtype="<i2").astype(np.float64)


def encode(samples: np.ndarray) -> bytes:
    """Clip float samples to the int16 range and return PCM16 bytes."""
    clipped = np.clip(np.round(samples), INT16_MIN, INT16_MAX)
    return clipped.astype("<i2").tobytes()


def rms(values: np.ndarray) -> float:
    """Root mean square of a sample array."""
    return float(np.sqrt(np.mean(np.square(values))))


def white_noise(rng: np.random.Generator, length: int) -> np.ndarray:
    """Gaussian white noise of the given length."""
    return rng.standard_normal(length)


def pink_noise(rng: np.random.Generator, length: int) -> np.ndarray:
    """White noise shaped to a 1/sqrt(frequency) spectrum, keeping DC at zero."""
    spectrum = np.fft.rfft(white_noise(rng, length))
    freqs = np.fft.rfftfreq(length, 1.0 / RATE)
    spectrum[1:] /= np.sqrt(freqs[1:])
    spectrum[0] = 0.0
    return np.fft.irfft(spectrum, n=length)


def babble_noise(rng: np.random.Generator, length: int) -> np.ndarray:
    """Six band-limited, amplitude-modulated noises mimicking overlapping talkers."""
    freqs = np.fft.rfftfreq(length, 1.0 / RATE)
    in_band = (freqs >= 200.0) & (freqs <= 3000.0)
    total = np.zeros(length, dtype=np.float64)
    for _ in range(6):
        spectrum = np.fft.rfft(white_noise(rng, length))
        spectrum[~in_band] = 0.0
        band = np.fft.irfft(spectrum, n=length)
        step = max(1, int(0.15 * RATE))
        points = max(2, length // step + 1)
        positions = np.arange(points) * step
        envelope = np.interp(np.arange(length), positions, rng.random(points))
        total += band * envelope
    return total


def normalise(noise: np.ndarray) -> np.ndarray:
    """Scale an array so its RMS is 1."""
    level = rms(noise)
    return noise if level == 0.0 else noise / level


def background_noise(rng: np.random.Generator, length: int) -> np.ndarray:
    """Equal mix of white, pink and babble noise at unit RMS."""
    return (
        normalise(white_noise(rng, length))
        + normalise(pink_noise(rng, length))
        + normalise(babble_noise(rng, length))
    ) / 3.0


def apply_noisy(line: np.ndarray, seed: int) -> np.ndarray:
    """Add generated background noise at 25 % of the line's RMS, clipped to int16."""
    noise = background_noise(np.random.default_rng(seed), len(line))
    target = 0.25 * rms(line) if rms(line) > 0.0 else 1000.0
    noise *= target / rms(noise) if rms(noise) > 0.0 else 0.0
    return line + noise


def bandpass(samples: np.ndarray, low: float, high: float, taper: float = 100.0) -> np.ndarray:
    """Keep the [low, high] band with a smooth taper of `taper` Hz at each edge."""
    spectrum = np.fft.rfft(samples)
    freqs = np.fft.rfftfreq(len(samples), 1.0 / RATE)
    gain = np.zeros(len(freqs), dtype=np.float64)
    gain[(freqs >= low) & (freqs <= high)] = 1.0
    ramp_low = (freqs >= low - taper) & (freqs < low)
    gain[ramp_low] = (freqs[ramp_low] - (low - taper)) / taper
    ramp_high = (freqs > high) & (freqs <= high + taper)
    gain[ramp_high] = ((high + taper) - freqs[ramp_high]) / taper
    return np.fft.irfft(spectrum * gain, n=len(samples))


def resample(samples: np.ndarray, rate: int) -> np.ndarray:
    """Resample to `rate` Hz and back to the original length with linear interpolation."""
    n = len(samples)
    if n == 0 or rate >= RATE:
        return samples
    step = RATE / rate
    indices = np.arange(0.0, n, step)
    down = np.interp(indices, np.arange(n), samples)
    return np.interp(np.arange(n), indices, down)


def apply_phone_band(line: np.ndarray) -> np.ndarray:
    """Band-limit to 300-3400 Hz, then pass through an 8 kHz telephone sampling."""
    band = bandpass(line, 300.0, 3400.0)
    return resample(band, 8000)


def stretch(line: np.ndarray, factor: float = 1.25) -> np.ndarray:
    """Slow the signal down by overlap-add of Hann windows without changing pitch."""
    n = len(line)
    window = max(2, int(0.040 * RATE))
    hop_in = max(1, int(0.020 * RATE))
    hop_out = max(1, int(0.025 * RATE))
    if n < window:
        return line
    hann = np.hanning(window)
    frames = list(range(0, n - window + 1, hop_in))
    if not frames:
        return line
    out_length = (len(frames) - 1) * hop_out + window
    summed = np.zeros(out_length, dtype=np.float64)
    weights = np.zeros(out_length, dtype=np.float64)
    for index, start in enumerate(frames):
        position = index * hop_out
        summed[position : position + window] += line[start : start + window] * hann
        weights[position : position + window] += hann
    stretched = np.where(weights > 1e-9, summed / np.maximum(weights, 1e-9), 0.0)
    return stretched


def quiet_point(line: np.ndarray, centre: int, window: int, radius: int) -> int:
    """Nearest sample to `centre` whose surrounding window has the lowest energy."""
    half = window // 2
    lo = max(half, centre - radius)
    hi = max(half, min(len(line) - half - 1, centre + radius))
    candidates = range(lo, hi + 1)
    return min(
        candidates,
        key=lambda c: (
            float(np.sum(np.square(line[c - half : c + half]))) if c - half >= 0 else float("inf")
        ),
    )


def apply_hesitant(line: np.ndarray) -> np.ndarray:
    """Stretch the line by 1.25x and insert two 250 ms silences inside it."""
    stretched = stretch(line)
    if len(stretched) < 2:
        return stretched
    pause = int(0.250 * RATE)
    window = int(0.010 * RATE)
    radius = int(0.100 * RATE)
    first = quiet_point(stretched, len(stretched) // 3, window, radius)
    second = quiet_point(stretched, len(stretched) * 2 // 3, window, radius)
    first = min(first, second)
    return np.concatenate(
        (
            stretched[:first],
            np.zeros(pause),
            stretched[first:second],
            np.zeros(pause),
            stretched[second:],
        )
    )


def apply_preset(pcm48: bytes, preset: str, seed: int = 0) -> bytes:
    """Return the line processed by one of the named audio presets."""
    if preset not in PRESETS:
        raise ValueError(f"Unknown audio preset: {preset}")
    if not pcm48:
        return b""
    line = to_samples(pcm48)
    if preset == "clean":
        return pcm48
    if preset == "noisy":
        return encode(apply_noisy(line, seed))
    if preset == "phone_band":
        return encode(apply_phone_band(line))
    return encode(apply_hesitant(line))
