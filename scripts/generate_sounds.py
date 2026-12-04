"""Generate the dashboard notification sounds from pure synthesis (no samples).

Usage:  py scripts/generate_sounds.py
Writes: www/assets/sounds/bell.mp3   boxing/wrestling ring bell, double strike
        www/assets/sounds/cheer.mp3  wildly cheering crowd (print completions)

Both are under 2 seconds, 44.1 kHz MP3 (bell mono, crowd stereo). Needs numpy, scipy and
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


def bell_strike(t, rng, f0, ring):
    """One strike: strong fundamental ring with a bright, fast-fading metallic clang."""
    # (ratio, amplitude, decay as a share of ring time)
    partials = [
        (1.00, 1.00, 1.00), (2.00, 0.28, 0.55), (2.76, 0.16, 0.35),
        (3.00, 0.10, 0.30), (4.20, 0.06, 0.18), (5.40, 0.04, 0.10),
    ]
    y = np.zeros_like(t)
    on = t >= 0
    tt = np.where(on, t, 0)
    for ratio, amp, share in partials:
        f = f0 * ratio
        decay = ring * share
        # A faint second mode adds a slow shimmer without muddying the tone.
        for detune, part in ((0.0, 0.9), (1.2, 0.1)):
            phase = rng.uniform(0, 2 * np.pi)
            y += amp * part * np.exp(-tt / decay) * np.sin(2 * np.pi * (f + detune) * tt + phase)
    # Clang: bright inharmonic modes of the struck brass that die away quickly.
    for ratio, amp, decay in ((2.32, 0.30, 0.16), (3.73, 0.24, 0.11), (5.18, 0.18, 0.07),
                              (6.91, 0.12, 0.05), (8.47, 0.08, 0.035)):
        for detune in (-3.0, 3.5):
            y += 0.5 * amp * np.exp(-tt / decay) * np.sin(
                2 * np.pi * (f0 * ratio + detune) * tt + rng.uniform(0, 2 * np.pi))
    # Hammer hit: a hard metallic transient.
    click = rng.standard_normal(len(t)) * np.exp(-tt / 0.004)
    y += 0.55 * bandpass(click, 2500, 10000)
    attack = np.minimum(1, tt / 0.0008)
    return y * attack * on


def bell(seconds=1.9):
    """Ring bell, struck twice in quick succession; the second strike rings out."""
    rng = np.random.default_rng(7)
    t = np.arange(int(seconds * SR)) / SR
    f0 = 1257.0
    gap = 0.17
    first = 0.8 * bell_strike(t, rng, f0, ring=0.22)
    # The second strike lands on the still-ringing bell and decays naturally.
    second = bell_strike(t - gap, rng, f0, ring=0.9)
    return normalize(fade(first + second, 0.0005, 0.3))


def formant_bank(x, formants, gain=1.0):
    """Parallel vowel resonators: (centre Hz, bandwidth Hz, amplitude)."""
    out = np.zeros_like(x)
    for fc, bw, amp in formants:
        lo, hi = max(60.0, fc - bw / 2), min(SR / 2 - 100, fc + bw / 2)
        out += amp * bandpass(x, lo, hi)
    return gain * out


# Shouted vowels (wider bandwidths than speech). Female voices shift up ~15%.
VOWELS = {
    "ah": [(800, 160, 1.0), (1250, 180, 0.7), (2700, 260, 0.35), (3500, 350, 0.15)],
    "eh": [(620, 140, 1.0), (1900, 200, 0.6), (2650, 260, 0.35), (3500, 350, 0.15)],
    "oo": [(380, 120, 1.0), (900, 160, 0.45), (2400, 260, 0.18), (3300, 350, 0.08)],
    "oh": [(560, 140, 1.0), (950, 160, 0.55), (2450, 260, 0.22), (3300, 350, 0.1)],
    "ee": [(330, 120, 1.0), (2300, 220, 0.5), (3000, 300, 0.35), (3700, 350, 0.15)],
    "ae": [(700, 160, 1.0), (1700, 200, 0.6), (2550, 260, 0.35), (3500, 350, 0.15)],
}
# Shout shapes: "woo!", "yeah!", "whoa!", a held "ahh", "hey!".
SHOUTS = [("oo", "ah"), ("eh", "ae"), ("oo", "oh"), ("ah", "ah"), ("eh", "ee"), ("oh", "ah")]


def arena_ir(rng, seconds=1.4, rt60=1.6):
    """Diffuse stereo arena reverb tail with a few early reflections."""
    n = int(seconds * SR)
    t = np.arange(n) / SR
    decay = np.exp(-6.9 * t / rt60)
    ir = []
    for _ in range(2):
        tail = rng.standard_normal(n) * decay * np.minimum(1, t / 0.02)
        tail = sosfilt(butter(2, 5000, fs=SR, output="sos"), tail)
        for d, g in ((0.011, 0.5), (0.023, 0.4), (0.037, 0.3), (0.052, 0.25)):
            tail[int((d + rng.uniform(-0.003, 0.003)) * SR)] += g * 8
        ir.append(tail / np.sqrt(np.sum(tail ** 2)))
    return ir


def cheer(seconds=1.9):
    """An arena erupting: hundreds of shouting voices, applause and whistles in stereo."""
    from scipy.signal import fftconvolve

    rng = np.random.default_rng(23)
    n = int(seconds * SR)
    t = np.arange(n) / SR
    buses = {}

    def add(key, ch, sig):
        buses.setdefault((key, ch), np.zeros(n))
        buses[(key, ch)] += sig

    for _ in range(420):
        female = rng.random() < 0.45
        near = rng.random() < 0.08
        f_base = rng.uniform(270, 460) if female else rng.uniform(150, 270)
        onset = abs(rng.normal(0.05, 0.12))
        dur = rng.uniform(0.5, 1.6)
        tt = t - onset
        on = (tt >= 0) & (tt <= dur)
        prog = np.clip(tt / dur, 0, 1)
        # Excited contour: scoop up into the shout, hold, then drop off.
        contour = 1 + rng.uniform(0.15, 0.45) * np.sin(np.pi * np.minimum(prog * 1.6, 1) * 0.5) \
            - rng.uniform(0.0, 0.25) * np.clip((prog - 0.75) / 0.25, 0, 1)
        jitter = np.cumsum(rng.standard_normal(n)) / np.sqrt(SR) * 0.06
        jitter = sosfilt(butter(1, 8, fs=SR, output="sos"), jitter)
        vib = 0.03 * np.sin(2 * np.pi * rng.uniform(5, 8) * t + rng.uniform(0, 6))
        f = f_base * contour * (1 + jitter + vib)
        phase = np.cumsum(f) / SR
        ph = phase % 1.0
        # Glottal pulse: sharp closure, softened upper harmonics, plus breath.
        glottal = np.where(ph < 0.6, np.sin(np.pi * ph / 0.6) ** 2, 0.0)
        glottal = np.diff(glottal, prepend=0) * 40
        breath = rng.standard_normal(n) * (0.35 + 0.35 * (ph < 0.6)) * rng.uniform(0.05, 0.15)
        src = glottal + breath
        env = on * np.minimum(1, np.clip(tt, 0, None) / rng.uniform(0.02, 0.08))
        env *= np.minimum(1, np.clip(onset + dur - t, 0, None) / rng.uniform(0.08, 0.25))
        level = (rng.uniform(1.4, 2.2) if near else rng.uniform(0.25, 0.8))
        a, b = SHOUTS[rng.integers(len(SHOUTS))]
        morph = np.clip((prog - 0.05) / 0.35, 0, 1)
        pan = rng.uniform(-1, 1)
        gl, gr = np.sqrt((1 - pan) / 2), np.sqrt((1 + pan) / 2)
        key_a = (a, female, near)
        key_b = (b, female, near)
        sig_a = level * env * (1 - morph) * src
        sig_b = level * env * morph * src
        for ch, g in ((0, gl), (1, gr)):
            add(key_a, ch, g * sig_a)
            add(key_b, ch, g * sig_b)

    voices = [np.zeros(n), np.zeros(n)]
    for (key, ch), sig in buses.items():
        vowel, female, near = key
        shift = 1.15 if female else 1.0
        fm = [(fc * shift, bw * shift, amp) for fc, bw, amp in VOWELS[vowel]]
        out = formant_bank(sig, fm)
        if not near:
            out = sosfilt(butter(2, 3800, fs=SR, output="sos"), out)  # distance dulls highs
        voices[ch] += out

    # Applause: each clapper claps ~4-7 Hz; a clap is 2-3 micro-bursts through its own hand resonance.
    claps = [np.zeros(n), np.zeros(n)]
    for _ in range(90):
        rate = rng.uniform(4, 7)
        pos = rng.uniform(0.02, 0.25)
        res = rng.uniform(900, 2400)
        pan = rng.uniform(-1, 1)
        gl, gr = np.sqrt((1 - pan) / 2), np.sqrt((1 + pan) / 2)
        hand = np.zeros(n)
        while pos < seconds - 0.03:
            i = int(pos * SR)
            for k in range(rng.integers(2, 4)):
                j = i + int(rng.uniform(0, 0.006) * SR)
                m = int(0.008 * SR)
                if j + m < n:
                    hand[j:j + m] += rng.uniform(0.5, 1) * rng.standard_normal(m) * np.exp(-np.arange(m) / (0.0015 * SR))
            pos += 1 / rate * rng.uniform(0.85, 1.15)
        hand = bandpass(hand, res * 0.6, res * 1.6) * rng.uniform(0.3, 1.0)
        claps[0] += gl * hand
        claps[1] += gr * hand

    # Two whistles riding over the top.
    whistles = [np.zeros(n), np.zeros(n)]
    for _ in range(2):
        onset = rng.uniform(0.2, 0.7)
        dur = rng.uniform(0.5, 0.8)
        tt = t - onset
        m = (tt >= 0) & (tt <= dur)
        f = rng.uniform(2400, 2800) * (1 + 0.18 * np.clip(tt / 0.15, 0, 1)) * (1 + 0.01 * np.sin(2 * np.pi * 6 * t))
        env = np.where(m, np.sin(np.pi * np.clip(tt / dur, 0, 1)) ** 0.5, 0)
        w = env * (np.sin(2 * np.pi * np.cumsum(f) / SR) + 0.08 * rng.standard_normal(n))
        pan = rng.uniform(-0.7, 0.7)
        whistles[0] += np.sqrt((1 - pan) / 2) * w
        whistles[1] += np.sqrt((1 + pan) / 2) * w

    def rms(x):
        return np.sqrt(np.mean(np.concatenate(x) ** 2)) + 1e-12

    vr, cr, wr = rms(voices), rms(claps), rms(whistles)
    dry = [voices[c] / vr + 0.3 * claps[c] / cr + 0.12 * whistles[c] / wr for c in range(2)]

    # Arena room: diffuse reverb glues the crowd into one big sound.
    ir = arena_ir(rng)
    wet = [fftconvolve(dry[c], ir[c])[:n] for c in range(2)]
    swell = np.minimum(1, t / 0.12) * (1 + 0.12 * np.clip((t - 0.3) / 0.8, 0, 1))
    out = np.stack([(0.75 * dry[c] + 0.6 * wet[c] / (rms([wet[c]]) / rms([dry[c]]))) * swell for c in range(2)], axis=1)
    out = sosfilt(butter(2, 90, btype="highpass", fs=SR, output="sos"), out, axis=0)
    # Shouting presence: lift 1.5-3.5 kHz so the voices cut through the room.
    out = out + 0.5 * sosfilt(butter(2, [1500, 3500], btype="bandpass", fs=SR, output="sos"), out, axis=0)
    for c in range(2):
        out[:, c] = fade(out[:, c], 0.004, 0.45)
    return normalize(out)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for name, data in (("bell", bell()), ("cheer", cheer())):
        path = OUT / f"{name}.mp3"
        sf.write(path, data.astype(np.float32), SR, format="MP3", subtype="MPEG_LAYER_III")
        info = sf.info(path)
        print(f"{path.name}: {info.duration:.2f} s, {path.stat().st_size} bytes")


if __name__ == "__main__":
    main()
