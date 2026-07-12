"""Transcode de áudio: PCM16 mono do TTS (24 kHz) → PCM16 mono 16 kHz.

O ESP toca PCM raw sem decoder, então a reamostragem acontece aqui (trivial no
servidor, frágil no device). Usa `scipy.signal.resample_poly` (polifásico) com
fatores derivados do gcd das taxas — 24 kHz→16 kHz vira up=2, down=3.
"""
from __future__ import annotations

from math import gcd

import numpy as np
from scipy.signal import resample_poly

from ..config import settings

_g = gcd(settings.output_sample_rate, settings.tts_sample_rate)
_UP = settings.output_sample_rate // _g     # 2 para 24k→16k
_DOWN = settings.tts_sample_rate // _g       # 3 para 24k→16k


def resample_pcm16(pcm_bytes: bytes) -> bytes:
    """Reamostra PCM16 mono LE de tts_sample_rate para output_sample_rate."""
    if not pcm_bytes:
        return b""
    if _UP == _DOWN:  # mesmas taxas → passthrough
        return pcm_bytes

    x = np.frombuffer(pcm_bytes, dtype="<i2")
    if x.size == 0:
        return b""

    y = resample_poly(x.astype(np.float32), _UP, _DOWN)
    y = np.clip(np.rint(y), -32768, 32767).astype("<i2")
    return y.tobytes()
