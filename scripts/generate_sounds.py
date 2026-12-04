"""Generate the dashboard notification sounds from pure synthesis (no samples).

Usage:  py scripts/generate_sounds.py
Writes: www/assets/sounds/bell.mp3   single boxing/wrestling ring bell strike
        www/assets/sounds/cheer.mp3  wildly cheering crowd (print completions)

Both are under 2 seconds, mono 44.1 kHz MP3. Needs numpy, scipy and
soundfile (libsndfile 1.1+ for MP3). The output is deterministic.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import butter, lfilter, sosfilt

SR = 44100
OUT = Path(__file__).resolve().parent.parent / "www" / "assets" / "sounds"


def bandpass(x, lo, hi, order=2):
    sos = butter(order, [lo, hi], btype="bandpass", fs=SR, output="sos")
    return sosfilt(sos, x)


def fade(x, fin=0.003, fout=0.25):
    n_in, n_out = int(fin * SR), int(fout * SR)
    x[:n_in] *= np.linspace(0, 1, n_in)
    x[-n_out:] *= np.cos(np.linspace(0, np.pi / 2, n_out)) ** 2
    return x


def normalize(x, peak=0.89):
    return x * (peak / np.max(np.abs(x)))


def bell(seconds=1.9):
    """One strike of a ring bell: bright inharmonic partials, long ring, hard clang."""
    rng = np.random.default_rng(7)
    t = np.arange(int(seconds * SR)) / SR
    f0 = 1046.0
    # (ratio, amplitude, decay seconds) for a small brass gong-style bell.
    partials = [
        (0.50, 0.30, 1.6), (1.00, 1.00, 1.3), (1.19, 0.45, 1.0), (1.50, 0.35, 0.9),
        (2.00, 0.55, 0.7), (2.51, 0.30, 0.45), (2.98, 0.22, 0.35), (4.07, 0.16, 0.22),
        (5.43, 0.10, 0.12), (6.79, 0.07, 0.08),
    ]
    y = np.zeros_like(t)
    for ratio, amp, decay in partials:
        f = f0 * ratio
        # Two slightly detuned modes per partial give the bell its shimmer.
        for detune, share in ((-0.9, 0.55), (1.1, 0.45)):
            phase = rng.uniform(0, 2 * np.pi)
            y += amp * share * np.exp(-t / decay) * np.sin(2 * np.pi * (f + detune) * t + phase)
    # Hammer clang: a short, bright noise burst.
    click = rng.standard_normal(len(t)) * np.exp(-t / 0.006)
    y += 0.6 * bandpass(click, 2500, 9000)
    return normalize(fade(y, 0.001, 0.35))


def cheer(seconds=1.9):
    """A crowd going wild: many shouting voices, whoops, whistles, claps and roar."""
    rng = np.random.default_rng(11)
    n = int(seconds * SR)
    t = np.arange(n) / SR
    y = np.zeros(n)

    # Voices: glottal-ish sawtooth through vowel formants, each with its own
    # onset, pitch glide and vibrato.
    vowels = [(730, 1090, 2440), (570, 840, 2410), (300, 2290, 3010),
              (520, 1190, 2390), (640, 1190, 2390), (440, 1020, 2240)]
    for _ in range(70):
        f_start = rng.uniform(130, 420)
        glide = rng.uniform(1.0, 1.6)  # shouts rise into "yeah!" and "whoo!"
        onset = rng.uniform(0.0, 0.35)
        dur = rng.uniform(0.6, seconds - onset)
        vib = rng.uniform(4.5, 7.0)
        tt = np.clip(t - onset, 0, None)
        prog = np.clip(tt / dur, 0, 1)
        f = f_start * (1 + (glide - 1) * np.sin(np.pi * prog * 0.5)) * (1 + 0.025 * np.sin(2 * np.pi * vib * tt))
        phase = np.cumsum(f) / SR
        src = 2 * (phase % 1.0) - 1
        env = np.where((t >= onset) & (t <= onset + dur), 1.0, 0.0)
        env *= np.minimum(1, tt / 0.06) * np.minimum(1, np.clip(onset + dur - t, 0, None) / 0.15)
        env *= 0.8 + 0.2 * np.sin(2 * np.pi * rng.uniform(2, 5) * tt + rng.uniform(0, 6))
        f1, f2, f3 = vowels[rng.integers(len(vowels))]
        voice = (bandpass(src, f1 * 0.85, f1 * 1.15) + 0.6 * bandpass(src, f2 * 0.88, f2 * 1.12)
                 + 0.25 * bandpass(src, f3 * 0.9, f3 * 1.1))
        y += 1.6 * env * voice * rng.uniform(0.4, 1.0)

    # Whistles: a few rising two-finger whistles.
    for _ in range(4):
        onset = rng.uniform(0.1, 0.9)
        dur = rng.uniform(0.35, 0.7)
        tt = t - onset
        m = (tt >= 0) & (tt <= dur)
        f = rng.uniform(2300, 2900) + 500 * np.clip(tt / dur, 0, 1) ** 0.5
        ph = np.cumsum(f) / SR
        env = np.where(m, np.sin(np.pi * np.clip(tt / dur, 0, 1)) ** 0.6, 0)
        y += 0.5 * env * np.sin(2 * np.pi * ph)

    # Claps: dense random short bursts.
    claps = np.zeros(n)
    for _ in range(140):
        i = int(rng.uniform(0.03, seconds - 0.05) * SR)
        k = int(0.012 * SR)
        claps[i:i + k] += rng.uniform(0.4, 1.0) * np.exp(-np.arange(k) / (0.0025 * SR)) * rng.standard_normal(k)
    y += 0.9 * bandpass(claps, 900, 5000)

    # Roar: broadband crowd noise under everything.
    roar = bandpass(rng.standard_normal(n), 250, 3500)
    y += 0.3 * roar * (0.6 + 0.4 * np.sin(2 * np.pi * 1.3 * t))

    # Arena: a quick swell, a short slap-back for space, then the fade.
    swell = np.minimum(1, t / 0.18)
    y *= swell
    delay = int(0.045 * SR)
    y[delay:] += 0.35 * y[:-delay]
    y = lfilter([1, -0.6], [1], y)  # slight presence lift
    y = sosfilt(butter(4, 7500, fs=SR, output="sos"), y)
    return normalize(fade(y, 0.005, 0.45))


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for name, data in (("bell", bell()), ("cheer", cheer())):
        path = OUT / f"{name}.mp3"
        sf.write(path, data.astype(np.float32), SR, format="MP3", subtype="MPEG_LAYER_III")
        info = sf.info(path)
        print(f"{path.name}: {info.duration:.2f} s, {path.stat().st_size} bytes")


if __name__ == "__main__":
    main()
