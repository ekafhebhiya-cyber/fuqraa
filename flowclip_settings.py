"""Local preferences and the three built-in FlowClip alert sounds."""

from functools import lru_cache
from io import BytesIO
import json
import math
import struct
import wave
import winsound

from flowclip_run import write_record


TONES = {
    "Classic chime": ("sine", ((880, 0, .18), (660, .23, .24))),
    "Soft pulse": ("sine", ((440, 0, .35), (587, .40, .30))),
    "Urgent alert": ("triangle", ((960, 0, .13), (780, .17, .13), (960, .34, .18))),
}


def read_preferences(path):
    try:
        preferences = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        preferences = {}
    if not isinstance(preferences, dict):
        preferences = {}
    theme = preferences.get("theme")
    tone = preferences.get("tone")
    return (
        theme if theme in ("Dark", "Light") else "Dark",
        tone if isinstance(tone, str) and tone in TONES else "Classic chime",
    )


def save_preferences(path, theme, tone):
    path.parent.mkdir(parents=True, exist_ok=True)
    write_record(path, {"theme": theme, "tone": tone})


@lru_cache(maxsize=len(TONES))
def tone_wave(name):
    shape, notes = TONES[name]
    sample_rate = 22050
    duration = max(start + length for _, start, length in notes)
    samples = bytearray(round(sample_rate * duration) * 2)
    for frequency, starts, lasts in notes:
        offset = round(starts * sample_rate)
        for index in range(min(round(lasts * sample_rate), len(samples) // 2 - offset)):
            moment = index / sample_rate
            phase = frequency * moment
            envelope = max(0, min(1, moment / .012, (lasts - moment) / .04))
            signal = math.sin(2 * math.pi * phase) if shape == "sine" else 4 * abs(phase % 1 - .5) - 1
            struct.pack_into("<h", samples, 2 * (offset + index), int(7500 * signal * envelope))
    buffer = BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setparams((1, 2, sample_rate, 0, "NONE", "not compressed"))
        audio.writeframes(samples)
    return buffer.getvalue()


def play_tone(name):
    winsound.PlaySound(tone_wave(name), winsound.SND_MEMORY | winsound.SND_NODEFAULT)
