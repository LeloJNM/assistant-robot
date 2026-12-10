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

from functools import lru_cache
from math import gcd

import numpy as np
from scipy.signal import firwin, resample_poly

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


@lru_cache(maxsize=8)
def _polyphase_bank(up: int, down: int) -> tuple[np.ndarray, int, int]:
    """Banco polifásico do filtro de `_design_filter`, por par de taxas.

    Linha `r` = coeficientes h[r], h[r+up], h[r+2up], ... (zero-padded até J).
    Devolve (banco J-colunas, J, half_len). Com cache: o par 24k→16k do TTS da
    OpenAI e o 22.05k→16k do Piper (engine local, item 2.7) são calculados uma
    vez só por processo, como o antigo `_H` pré-computado no import.
    """
    h = _design_filter(up, down)
    n_taps = h.size
    j = -(-n_taps // up)  # ceil
    padded = np.zeros(j * up, dtype=np.float64)
    padded[:n_taps] = h
    bank = padded.reshape(j, up).T.copy()  # bank[r, k] = h[r + k*up]
    return bank, j, (n_taps - 1) // 2


class StreamingResampler:
    """Resampler com estado para uso chunk-a-chunk sem artefatos nas bordas.

    Matematicamente é o resampling clássico em 3 passos — upsample por `up`
    (zeros), FIR anti-aliasing (o mesmo filtro Kaiser do `resample_poly`),
    decimação por `down` — mas calculado na forma POLIFÁSICA: cada amostra de
    saída y[m] = Σ_k bank[r][k] · x[p//up − k], com p = m·down e r = p mod up.
    Só as amostras que sobrevivem à decimação são calculadas e os zeros
    inseridos nunca são multiplicados. Isso importa para razões "feias": 24k→16k
    é up=2/down=3, mas 22.05k→16k (Piper, item 2.7) é up=320/down=441 — no
    caminho ingênuo (lfilter sobre o sinal sobreamostrado) seriam bilhões de
    operações por segundo de áudio.

    O estado entre pushes é o histórico das últimas J−1 amostras de entrada
    (J = taps por fase) e o índice da próxima amostra de saída — por isso N
    chunks produzem exatamente os mesmos bytes que 1 push grande.

    Taxas: `src_rate`/`dst_rate` (default: `settings.tts_sample_rate` →
    `settings.output_sample_rate`, i.e. 24 kHz → 16 kHz).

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

    def __init__(self, src_rate: int | None = None, dst_rate: int | None = None) -> None:
        src = src_rate or settings.tts_sample_rate
        dst = dst_rate or settings.output_sample_rate
        g = gcd(src, dst)
        self._up = dst // g
        self._down = src // g
        self._passthrough = self._up == self._down
        if not self._passthrough:
            self._bank, self._j, self._half_len = _polyphase_bank(self._up, self._down)
            # Histórico de entrada; começa com J−1 zeros = silêncio antes do
            # sinal (equivale ao zi=0 do lfilter da versão anterior).
            self._buf = np.zeros(self._j - 1, dtype=np.float64)
            self._buf_start = -(self._j - 1)  # índice global de _buf[0]
        self._n_in = 0       # amostras de entrada consumidas
        self._next_out = 0   # índice global da próxima amostra de saída
        self._has_data = False
        self._flushed = False

    def push(self, pcm_bytes: bytes) -> bytes:
        """Recebe PCM16 LE em src_rate, devolve PCM16 LE em dst_rate (pode ser vazio)."""
        if self._passthrough:
            return pcm_bytes
        if not pcm_bytes:
            return b""

        new = np.frombuffer(pcm_bytes, dtype="<i2").astype(np.float64)
        if new.size == 0:
            return b""

        self._has_data = True
        self._buf = np.concatenate((self._buf, new))
        self._n_in += new.size

        # Saída m é calculável quando p//up ≤ última entrada, p = m·down.
        last_m = (self._n_in * self._up - 1) // self._down
        if last_m < self._next_out:
            return b""
        ms = np.arange(self._next_out, last_m + 1, dtype=np.int64)
        p = ms * self._down
        phases = p % self._up
        base = p // self._up - self._buf_start
        idx = base[:, None] - np.arange(self._j, dtype=np.int64)[None, :]
        y = (self._buf[idx] * self._bank[phases]).sum(axis=1)
        self._next_out = last_m + 1

        # Descarta o histórico que nenhuma saída futura vai ler.
        next_base = (self._next_out * self._down) // self._up
        keep_from = next_base - (self._j - 1) - self._buf_start
        if keep_from > 0:
            self._buf = self._buf[keep_from:]
            self._buf_start += keep_from

        out = np.clip(np.rint(y), -32768, 32767).astype("<i2")
        return out.tobytes()

    def flush(self) -> bytes:
        """Drena o tail do filtro FIR empurrando silêncio.

        Chama uma vez ao final do stream. Após flush(), a instância não
        deve ser reutilizada.
        """
        if self._passthrough or self._flushed or not self._has_data:
            return b""
        self._flushed = True

        # O delay de grupo do filtro é half_len amostras na taxa upsampled.
        # Empurramos half_len/up + 1 amostras de silêncio na entrada para
        # drenar as últimas amostras retidas no delay line.
        drain_samples = self._half_len // self._up + 1
        silence = np.zeros(drain_samples, dtype="<i2")
        return self.push(silence.tobytes())
