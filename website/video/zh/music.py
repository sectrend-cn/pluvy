"""Synthesize the soundtrack on the beat grid and hit points in timeline.js.

uv run --python 3.12 --with numpy --with scipy --with soundfile python music.py <output.wav>
"""

import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import butter, fftconvolve, sosfilt

RATE = 48000
TIMELINE = json.loads(
    (Path(__file__).parent / "timeline.js").read_text().split("=", 1)[1].strip().rstrip(";")
)
BEAT = 60 / TIMELINE["bpm"]
BAR = 4 * BEAT
DURATION = TIMELINE["duration"]
STARTS = {scene["id"]: scene["start"] for scene in TIMELINE["scenes"]}
HITS = TIMELINE["hits"]
SIZE = int(DURATION * RATE)
RNG = np.random.default_rng(20261223)
CHORDS = {"Am": (45, 60, 64, 69), "F": (41, 57, 60, 65), "C": (48, 60, 64, 67), "G": (43, 59, 62, 67)}
LOOP = ("Am", "F", "C", "G")
ENDING = ("F", "G", "Am", "Am")


def frequency(note: float) -> float:
    return 440 * 2 ** ((note - 69) / 12)


def seconds(length: float) -> np.ndarray:
    return np.arange(int(length * RATE)) / RATE


def filtered(audio: np.ndarray, cutoff: float | tuple[float, float], kind: str) -> np.ndarray:
    return sosfilt(butter(2, cutoff, kind, fs=RATE, output="sos"), audio)


def saw(note: float, t: np.ndarray, detune: float = 0.0) -> np.ndarray:
    return 2 * ((frequency(note + detune) * t + RNG.random()) % 1) - 1


def add(track: np.ndarray, sound: np.ndarray, at: float, gain: float = 1.0, pan: float = 0.0) -> None:
    begin = int(round(at * RATE))
    sound = sound[: max(0, SIZE - begin)]
    track[0, begin : begin + len(sound)] += sound * gain * np.sqrt((1 - pan) / 2)
    track[1, begin : begin + len(sound)] += sound * gain * np.sqrt((1 + pan) / 2)


def chord_at(bar: int) -> tuple[int, ...]:
    bars = round(DURATION / BAR)
    if bar >= bars - len(ENDING):
        return CHORDS[ENDING[bar - bars + len(ENDING)]]
    return CHORDS[LOOP[(bar - round(HITS["drop"] / BAR)) % len(LOOP)]]


def kick() -> np.ndarray:
    t = seconds(0.4)
    return np.sin(2 * np.pi * (48 * t + 11 * (1 - np.exp(-t * 28)))) * np.exp(-t * 9)


def hat(decay: float) -> np.ndarray:
    t = seconds(0.2)
    return filtered(RNG.standard_normal(len(t)), 8000, "highpass") * np.exp(-t * decay)


def clap() -> np.ndarray:
    t = seconds(0.3)
    return filtered(RNG.standard_normal(len(t)), (900, 5000), "bandpass") * np.exp(-t * 17)


def pluck(note: float, cutoff: float) -> np.ndarray:
    t = seconds(0.34)
    return filtered(saw(note, t) + saw(note, t, 0.09), cutoff, "lowpass") * np.exp(-t * 12)


def bass(note: float) -> np.ndarray:
    t = seconds(BEAT / 2)
    body = filtered(saw(note, t), 420, "lowpass") + 0.8 * np.sin(2 * np.pi * frequency(note) * t)
    return body * np.minimum(1, t * 250) * np.exp(-t * 5)


def pad(notes: tuple[int, ...]) -> np.ndarray:
    t = seconds(BAR + 0.5)
    voices = sum(saw(note, t, shift) for note in notes for shift in (-0.08, 0.08))
    return filtered(voices, 1300, "lowpass") * np.minimum(1, t / 0.35) * np.minimum(1, (t[-1] - t) / 0.5)


def riser(length: float) -> np.ndarray:
    t = seconds(length)
    ramp = t / length
    noise = filtered(RNG.standard_normal(len(t)), 2500, "highpass")
    tone = np.sin(2 * np.pi * np.cumsum(180 * 2 ** (ramp * 2.5)) / RATE)
    return (0.5 * noise + 0.35 * tone) * ramp**2.5


def impact(low: float) -> np.ndarray:
    t = seconds(2.2)
    boom = np.sin(2 * np.pi * (low * t + 9 * (1 - np.exp(-t * 14)))) * np.exp(-t * 2.6)
    return boom + 0.25 * filtered(RNG.standard_normal(len(t)), 3500, "lowpass") * np.exp(-t * 5)


def chime(notes: tuple[int, ...]) -> np.ndarray:
    t = seconds(1.6)
    return sum(np.sin(2 * np.pi * frequency(note) * t) for note in notes) * np.exp(-t * 3.5)


def alarm() -> np.ndarray:
    t = seconds(0.5)
    return filtered(saw(44, t) + saw(45, t), 1100, "lowpass") * np.exp(-t * 6)


def drums(track: np.ndarray, kicks: list[float]) -> None:
    for step in range(round(DURATION / BEAT)):
        at = step * BEAT
        breakdown = HITS["fail"] <= at < HITS["pass"] or HITS["drop"] - BAR <= at < HITS["drop"]
        if at < STARTS["title"] or at >= STARTS["outro"] or breakdown:
            continue
        add(track, kick(), at, 0.95)
        kicks.append(at)
        if at >= STARTS["arms"]:
            add(track, hat(42), at + BEAT / 2, 0.2, 0.25)
        if at >= HITS["drop"]:
            for quarter in (1, 3):
                add(track, hat(85), at + quarter * BEAT / 4, 0.1, -0.3)
            if step % 2:
                add(track, clap(), at, 0.42)
    for index in range(16):
        add(track, clap(), HITS["drop"] - BAR + index * BEAT / 4, 0.05 + 0.02 * index)


def harmony(music: np.ndarray, wet: np.ndarray) -> None:
    for bar in range(round(DURATION / BAR)):
        at = bar * BAR
        root, *upper = chord_at(bar)
        full = HITS["drop"] <= at < STARTS["end"]
        sound = pad((root, *upper))
        add(music, sound, at, 0.055, -0.4)
        add(music, np.roll(sound, 400), at, 0.055, 0.4)
        for step in range(16):
            note = (*upper, upper[0] + 12)[(step * 3) % 4] + (12 if step % 8 >= 4 else 0)
            level = 0.2 if full else 0.13
            cutoff = 3800 if full else 900 + 1700 * at / DURATION
            add(wet, pluck(note, cutoff), at + step * BEAT / 4, level, 0.5 * (-1) ** step)
        quiet = HITS["fail"] <= at < HITS["pass"]
        if STARTS["title"] <= at < STARTS["outro"] and not quiet:
            for step in range(8):
                add(music, bass(root - 12 if root > 43 else root), at + step * BEAT / 2, 0.34)
        if full:
            for beat, note in ((0, upper[2] + 12), (1.5, upper[1] + 12), (2.5, upper[2] + 14)):
                add(wet, pluck(note, 5200), at + beat * BEAT, 0.3)


def accents(wet: np.ndarray) -> None:
    for name in ("title", "outro"):
        add(wet, riser(1.8), STARTS[name] - 1.8, 0.16)
        add(wet, impact(46), STARTS[name], 0.6)
    add(wet, riser(BAR * 2), HITS["drop"] - BAR * 2, 0.32)
    add(wet, impact(41), HITS["drop"], 0.95)
    add(wet, alarm(), HITS["fail"], 0.45)
    add(wet, impact(38), HITS["fail"], 0.55)
    add(wet, chime((76, 81, 88)), HITS["pass"], 0.13)
    for scene in ("arms", "terminal", "violations", "correct", "code", "end"):
        add(wet, riser(0.5)[::-1], STARTS[scene], 0.09)


def reverb(audio: np.ndarray) -> np.ndarray:
    t = seconds(1.8)
    tails = [filtered(RNG.standard_normal(len(t)), 5000, "lowpass") * np.exp(-t * 3.6) for _ in range(2)]
    return np.stack([fftconvolve(side, tail)[:SIZE] for side, tail in zip(audio, tails)]) * 0.02


def main() -> None:
    beat, music, wet = (np.zeros((2, SIZE)) for _ in range(3))
    kicks: list[float] = []
    drums(beat, kicks)
    harmony(music, wet)
    accents(wet)
    duck = np.ones(SIZE)
    for at in kicks:
        begin = int(at * RATE)
        shape = 1 - 0.65 * np.exp(-seconds(BEAT) * 9)
        duck[begin : begin + len(shape)] = shape[: SIZE - begin]
    mix = beat + (music + wet) * duck + reverb(wet + 0.6 * music)
    now = np.arange(SIZE) / RATE
    mix *= np.minimum(1, now / 0.05) * np.clip((DURATION - now) / 2.5, 0, 1)
    master = np.tanh(mix * 1.1)
    sf.write(sys.argv[1], (master / np.abs(master).max() * 0.54).T, RATE)


if __name__ == "__main__":
    main()
