"""Exercise the installed faster-whisper/PyAV decoder without downloading an ASR model."""

import io
import math
import struct
import wave

import numpy as np
from faster_whisper.audio import decode_audio

encoded = io.BytesIO()
pcm = b"".join(
    struct.pack("<h", int(10000 * math.sin(2 * math.pi * 440 * i / 48000))) for i in range(48000)
)
with wave.open(encoded, "wb") as output:
    output.setnchannels(1)
    output.setsampwidth(2)
    output.setframerate(48000)
    output.writeframes(pcm)
encoded.seek(0)
audio = decode_audio(encoded, sampling_rate=16000)
assert audio.shape == (16000,)
assert audio.dtype == np.float32
assert np.isfinite(audio).all() and np.abs(audio).max() > 0.2
print("Whisper audio decode and resampling passed")
