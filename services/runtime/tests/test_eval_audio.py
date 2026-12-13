"""Evals T-7 (#148): each audio preset changes the caller's audio in its documented way (AC-8)."""

import numpy as np
import pytest

from ovas_runtime.eval_audio import PRESETS, apply_preset

RATE = 48_000


def tone(seconds: float = 1.0) -> bytes:
    """A mono PCM16 line with energy at 200 Hz, 1 kHz and 5 kHz, so band limits are measurable."""
    t = np.arange(int(RATE * seconds)) / RATE
    wave = sum(np.sin(2 * np.pi * f * t) * 3000 for f in (200, 1000, 5000))
    return np.asarray(wave, dtype="<i2").tobytes()


def samples(pcm: bytes) -> np.ndarray:
    return np.frombuffer(pcm, dtype="<i2").astype(np.float64)


def band_power(pcm: bytes, low: float, high: float) -> float:
    """Spectral power between two frequencies (Hz)."""
    x = samples(pcm)
    spectrum = np.abs(np.fft.rfft(x)) ** 2
    freqs = np.fft.rfftfreq(len(x), 1 / RATE)
    return float(spectrum[(freqs >= low) & (freqs <= high)].sum())


def test_the_four_presets_are_named():  # evals FR-11
    assert set(PRESETS) == {"clean", "noisy", "phone_band", "hesitant"}


def test_clean_is_the_line_untouched():  # evals AC-8
    line = tone()
    assert apply_preset(line, "clean") == line


def test_noisy_mixes_in_noise_but_keeps_the_line_audible():  # evals AC-8
    line = tone()
    out = apply_preset(line, "noisy")
    assert len(out) == len(line) and out != line
    added = samples(out) - samples(line)
    assert np.sqrt(np.mean(added**2)) > 100  # noise is really there
    assert np.corrcoef(samples(out), samples(line))[0, 1] > 0.8  # and the speech still dominates
    assert np.abs(samples(out)).max() <= 32767  # no wrap-around


def test_noise_is_generated_and_repeatable():  # evals FR-11
    line = tone()
    assert apply_preset(line, "noisy", seed=1) == apply_preset(line, "noisy", seed=1)
    assert apply_preset(line, "noisy", seed=1) != apply_preset(line, "noisy", seed=2)


def test_phone_band_keeps_300_to_3400_hz_and_cuts_the_rest():  # evals AC-8
    line = tone()
    out = apply_preset(line, "phone_band")
    assert len(out) == len(line)
    assert band_power(out, 4000, 24000) < band_power(line, 4000, 24000) * 0.01  # 5 kHz gone
    assert band_power(out, 0, 100) < band_power(line, 0, 300) * 0.05 + 1  # nothing below the band
    assert band_power(out, 800, 1200) > band_power(line, 800, 1200) * 0.5  # 1 kHz kept


def test_hesitant_is_slower_with_pauses_inside_the_line():  # evals AC-8
    line = tone()
    out = samples(apply_preset(line, "hesitant"))
    assert len(out) >= len(line) // 2 * 1.2  # at least 20 % longer (len is bytes: 2 per sample)
    quiet = np.abs(out) < 50
    run = best = 0
    for i, q in enumerate(quiet):
        run = run + 1 if q else 0
        if run > best and i < len(out) - 1:
            best = run
    inside = quiet[int(0.05 * RATE) : -int(0.05 * RATE)]
    longest = max(
        (len(g) for g in "".join("1" if q else "0" for q in inside).split("0")), default=0
    )
    assert longest >= int(0.15 * RATE)  # a pause of at least 150 ms inside the line


def test_empty_audio_and_unknown_presets():  # evals FR-11
    assert apply_preset(b"", "noisy") == b""
    with pytest.raises(ValueError):
        apply_preset(tone(), "underwater")
