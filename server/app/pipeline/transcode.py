"""Transcode de áudio: PCM16 mono do TTS (24 kHz) → PCM16 mono 16 kHz.

O ESP toca PCM raw sem decoder, então a reamostragem acontece aqui (trivial no
servidor, frágil no device). Usa `scipy.signal.resample_poly` (polifásico) com
fatores derivados do gcd das taxas — 24 kHz→16 kHz vira up=2, down=3.

StreamingResampler implementa a mesma reamostragem polifásica mas com estado
contínuo entre chamadas: o filtro FIR opera via `scipy.signal.lfilter` com zi/zf
(condições iniciais/finais) preservados entre pushes, garantindo continuidade
perfeita sem estalos nas bordas dos chunks.

Decisão de design (ref. IMPLEMENTATION_CHECKLIST.md):
  Abordagem escolhida: upsample→lfilter com estado→decimate, acumulando ~300 ms
  de áudio 24 kHz antes de cada push (configurável em tts.py). Isso garante:
  - Continuidade perfeita do filtro FIR via zi/zf (sem estalos nas bordas)
  - Latência ~300 ms até o primeiro chunk de áudio 16 kHz (vs ~1.6 s inteiro)
  - Mesma qualidade de filtragem do batch (filtro Kaiser idêntico ao resample_poly)
  Alternativas descartadas:
  - upfirdn com overlap manual: estado difícil de gerenciar com up/down rationals
  - resample_poly por chunk sem estado: estalos audíveis nas bordas (confirmado)
  - resampler externo (soxr/samplerate): dependência extra desnecessária
"""
from __future__ import annotations

from math import gcd

import numpy as np
from scipy.signal import firwin, lfilter, lfilter_zi, resample_poly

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


# Caminho INVERSO (entrada do RealtimeEngine, checklist 2.6): output_sample_rate
# (16 kHz do WAV do ESP) → tts_sample_rate (24 kHz, único formato que a Realtime
# API aceita). up=3, down=2 para 16k→24k. Batch (não streaming): a entrada é 1
# WAV inteiro por turno, então não há bordas de chunk para costurar.
_g_in = gcd(settings.tts_sample_rate, settings.output_sample_rate)
_IN_UP = settings.tts_sample_rate // _g_in       # 3 para 16k→24k
_IN_DOWN = settings.output_sample_rate // _g_in   # 2 para 16k→24k


def resample_pcm16_to_24k(pcm_bytes: bytes) -> bytes:
    """Reamostra PCM16 mono LE de output_sample_rate para tts_sample_rate.

    Inverso de `resample_pcm16`: 16 kHz → 24 kHz. Usado pelo RealtimeEngine para
    subir o áudio do usuário (a Realtime API exige PCM16 24 kHz).
    """
    if not pcm_bytes:
        return b""
    if _IN_UP == _IN_DOWN:  # mesmas taxas → passthrough
        return pcm_bytes

    x = np.frombuffer(pcm_bytes, dtype="<i2")
    if x.size == 0:
        return b""

    y = resample_poly(x.astype(np.float32), _IN_UP, _IN_DOWN)
    y = np.clip(np.rint(y), -32768, 32767).astype("<i2")
    return y.tobytes()


def _design_filter(up: int, down: int) -> np.ndarray:
    """Projeta o FIR anti-aliasing idêntico ao que resample_poly usa internamente.

    Reproduz a lógica de scipy: filtro de ordem 2*max(up,down)*10+1,
    cutoff em 1/max(up,down), escalado por `up` para operar na taxa upsampled.
    """
    max_rate = max(up, down)
    half_len = 10 * max_rate
    n_taps = 2 * half_len + 1
    f_c = 1.0 / max_rate
    h = firwin(n_taps, f_c, window=("kaiser", 5.0))
    h *= up  # escala para compensar a energia perdida na inserção de zeros
    return h.astype(np.float64)


# Filtro pré-computado no import — mesmo para todas as instâncias de
# StreamingResampler (depende só de _UP/_DOWN, que são constantes do módulo).
_H = _design_filter(_UP, _DOWN) if _UP != _DOWN else np.array([], dtype=np.float64)


class StreamingResampler:
    """Resampler com estado para uso chunk-a-chunk sem artefatos nas bordas.

    Implementa o resampling polifásico em 3 passos clássicos:
    1. Upsample por _UP (inserção de zeros)
    2. Filtro FIR anti-aliasing via lfilter com estado (zi/zf)
    3. Downsample por _DOWN (decimação)

    O estado do filtro (zf) é salvo entre chamadas de push(), garantindo
    continuidade perfeita. A fase do downsample também é rastreada para
    manter alinhamento correto entre chunks.

    Uso::

        rs = StreamingResampler()
        for raw_chunk in stream:
            pcm16k = rs.push(raw_chunk)
            if pcm16k:
                yield pcm16k
        tail = rs.flush()
        if tail:
            yield tail
    """

    def __init__(self) -> None:
        if _H.size > 0:
            # Estado do filtro: condições iniciais para lfilter.
            # lfilter_zi retorna a resposta ao degrau unitário do filtro,
            # que usamos escalada por 0 (início do sinal = silêncio).
            self._zi = lfilter_zi(_H, 1.0) * 0.0
        else:
            self._zi = None
        # Fase do downsampler: em qual posição do ciclo de _DOWN estamos.
        self._down_phase = 0
        self._has_data = False
        self._flushed = False

    def push(self, pcm_bytes: bytes) -> bytes:
        """Recebe PCM16 LE 24 kHz, devolve PCM16 LE 16 kHz (pode ser vazio)."""
        if _UP == _DOWN:
            return pcm_bytes
        if not pcm_bytes:
            return b""

        new = np.frombuffer(pcm_bytes, dtype="<i2").astype(np.float64)
        if new.size == 0:
            return b""

        self._has_data = True

        # 1. Upsample: insere _UP-1 zeros entre cada amostra.
        upsampled = np.zeros(new.size * _UP, dtype=np.float64)
        upsampled[::_UP] = new

        # 2. Filtro FIR com estado contínuo.
        filtered, self._zi = lfilter(_H, 1.0, upsampled, zi=self._zi)

        # 3. Downsample: pega cada _DOWN-ésima amostra, respeitando a fase.
        decimated = filtered[self._down_phase::_DOWN]

        # Atualiza a fase para o próximo chunk.
        total_up = len(filtered)
        next_sample_pos = self._down_phase + len(decimated) * _DOWN
        self._down_phase = next_sample_pos - total_up

        if decimated.size == 0:
            return b""

        out = np.clip(np.rint(decimated), -32768, 32767).astype("<i2")
        return out.tobytes()

    def flush(self) -> bytes:
        """Drena o tail do filtro FIR empurrando silêncio.

        Chama uma vez ao final do stream. Após flush(), a instância não
        deve ser reutilizada.
        """
        if _UP == _DOWN or self._flushed or not self._has_data:
            return b""
        self._flushed = True

        # O delay do grupo do filtro é half_len amostras na taxa upsampled.
        # Empurramos half_len/_UP + 1 amostras de silêncio no input para
        # drenar as últimas amostras retidas no delay line.
        half_len = (_H.size - 1) // 2
        drain_samples = half_len // _UP + 1
        silence = np.zeros(drain_samples, dtype="<i2")
        return self.push(silence.tobytes())
