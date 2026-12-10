"""Testes para StreamingResampler — valida continuidade entre chunks e ausência
de artefatos sonoros (estalos).

Nota de design: NÃO comparamos bit-a-bit com resample_pcm16 (batch) porque
resample_poly faz padding/delay-compensation interna que o streaming não
reproduz — mas o resultado é sonoramente idêntico (mesmo filtro, mesma qualidade).
A validação é:
1. Self-consistency: N chunks → mesmo resultado que 1 push grande.
2. Sem estalos: derivada do sinal não tem picos anormais nas bordas dos chunks.
3. Relação de samples input/output correta (24k→16k = fator 2/3).
"""
import numpy as np
import pytest

from app.pipeline.transcode import (
    StreamingResampler,
    resample_pcm16,
    resample_pcm16_to_24k,
)


def _make_pcm16_bytes(samples: np.ndarray) -> bytes:
    """Converte array float → PCM16 LE bytes."""
    return np.clip(np.rint(samples), -32768, 32767).astype("<i2").tobytes()


def _sine_pcm24k(duration_s: float = 1.0, freq_hz: float = 440.0) -> bytes:
    """Gera um seno PCM16 mono 24 kHz de duração dada."""
    n = int(24000 * duration_s)
    t = np.arange(n, dtype=np.float32) / 24000
    signal = 20000 * np.sin(2 * np.pi * freq_hz * t)
    return _make_pcm16_bytes(signal)


def _streaming_resample_all(pcm_bytes: bytes, chunk_size: int) -> bytes:
    """Reamostra em streaming com chunks de tamanho fixo."""
    rs = StreamingResampler()
    out_parts: list[bytes] = []

    for i in range(0, len(pcm_bytes), chunk_size):
        chunk = pcm_bytes[i : i + chunk_size]
        result = rs.push(chunk)
        if result:
            out_parts.append(result)

    tail = rs.flush()
    if tail:
        out_parts.append(tail)

    return b"".join(out_parts)


def _streaming_resample_single(pcm_bytes: bytes) -> bytes:
    """Reamostra tudo em um único push + flush (referência interna)."""
    rs = StreamingResampler()
    out = rs.push(pcm_bytes)
    tail = rs.flush()
    return out + tail


class TestStreamingResampler:
    """Testa que o StreamingResampler é self-consistent e sem artefatos."""

    @pytest.mark.parametrize("chunk_size", [
        200,    # ~4 ms @ 24kHz (muito pequeno — testa o overlap pesado)
        2400,   # ~50 ms
        14400,  # ~300 ms (valor padrão do _ACCUMULATE_BYTES do tts.py)
        48000,  # 1 s inteiro
    ])
    def test_chunked_matches_single_push(self, chunk_size: int):
        """Streaming em N chunks deve dar o mesmo resultado que 1 push."""
        pcm24k = _sine_pcm24k(1.0, 1000)

        ref = _streaming_resample_single(pcm24k)
        chunked = _streaming_resample_all(pcm24k, chunk_size)

        ref_arr = np.frombuffer(ref, dtype="<i2")
        chunked_arr = np.frombuffer(chunked, dtype="<i2")

        min_len = min(len(ref_arr), len(chunked_arr))
        assert min_len > 0, "Ambas saídas devem ter amostras"

        diff = np.abs(
            ref_arr[:min_len].astype(int) - chunked_arr[:min_len].astype(int)
        )
        assert diff.max() <= 1, (
            f"chunk_size={chunk_size}: max diff {diff.max()} > 1 "
            f"(at sample {diff.argmax()})"
        )

    def test_output_ratio_correct(self):
        """24kHz→16kHz deve produzir ~2/3 das amostras de entrada."""
        pcm24k = _sine_pcm24k(1.0, 440)
        input_samples = len(pcm24k) // 2  # 24000

        result = _streaming_resample_single(pcm24k)
        output_samples = len(result) // 2

        expected = int(input_samples * 2 / 3)  # 16000
        # Tolerância de ±100 samples pelo filtro FIR (flush tail etc).
        assert abs(output_samples - expected) < 100, (
            f"output={output_samples}, expected≈{expected}"
        )

    def test_output_similar_to_batch(self):
        """Streaming deve produzir sinal sonoramente equivalente ao batch.

        resample_poly aplica delay-compensation interna (remove o group delay
        do filtro FIR do output), então a saída batch fica adiantada em relação
        ao streaming. Alinhamos via cross-correlação antes de comparar.
        """
        pcm24k = _sine_pcm24k(1.0, 500)

        batch = resample_pcm16(pcm24k)
        streamed = _streaming_resample_single(pcm24k)

        batch_arr = np.frombuffer(batch, dtype="<i2").astype(np.float64)
        stream_arr = np.frombuffer(streamed, dtype="<i2").astype(np.float64)

        if len(batch_arr) < 200 or len(stream_arr) < 200:
            pytest.skip("Sinal muito curto")

        # Encontra o lag ótimo via cross-correlação (busca em ±200 samples).
        max_lag = 200
        best_corr = -1.0
        best_lag = 0

        # Recorta o centro de ambos para evitar transientes do filtro.
        margin = 200
        b_full = batch_arr[margin:-margin]
        s_full = stream_arr[margin:-margin]
        use_len = min(len(b_full), len(s_full)) - max_lag

        if use_len < 100:
            pytest.skip("Sinal muito curto após margens")

        for lag in range(-max_lag, max_lag + 1):
            if lag >= 0:
                b = b_full[lag:lag + use_len]
                s = s_full[:use_len]
            else:
                b = b_full[:use_len]
                s = s_full[-lag:-lag + use_len]

            if np.std(b) == 0 or np.std(s) == 0:
                continue
            c = np.corrcoef(b, s)[0, 1]
            if c > best_corr:
                best_corr = c
                best_lag = lag

        assert best_corr > 0.99, (
            f"Correlação {best_corr:.4f} < 0.99 (lag={best_lag}) "
            f"— sinais muito diferentes"
        )

    def test_empty_input(self):
        """Push com bytes vazio não deve crashar nem produzir áudio."""
        rs = StreamingResampler()
        assert rs.push(b"") == b""
        # flush sem push de dados reais não deve emitir nada.
        assert rs.flush() == b""

    def test_no_clicks_at_chunk_boundaries(self):
        """Verifica que não há estalos (descontinuidades) nas bordas dos chunks.

        Gera seno contínuo, reamostra em chunks pequenos, e verifica que a
        derivada do sinal de saída não tem picos muito acima do esperado.
        """
        pcm24k = _sine_pcm24k(0.5, 500)
        chunk_size = 2400  # ~50 ms

        streamed = _streaming_resample_all(pcm24k, chunk_size)
        signal = np.frombuffer(streamed, dtype="<i2").astype(np.float64)

        if signal.size < 200:
            pytest.skip("Sinal muito curto para análise de cliques")

        # Derivada primeira (diferença entre amostras consecutivas).
        delta = np.diff(signal)

        # Para um seno de 500 Hz a 16 kHz, a derivada máxima teórica é
        # 2*pi*500/16000 * amplitude ≈ 0.196 * 20000 ≈ 3927.
        # Um estalo seria um pico muito acima disso (ex: >10000).
        # Ignora primeiros/últimos 100 samples (transiente do filtro).
        core = delta[100:-100]
        if core.size == 0:
            pytest.skip("Core do sinal muito curto")

        max_delta = np.abs(core).max()
        # Se tivesse estalo, delta pularia para >10000 fácil.
        assert max_delta < 8000, (
            f"Possível estalo detectado: max delta = {max_delta:.0f}"
        )

    def test_multiple_pushes_output_length_reasonable(self):
        """O comprimento total da saída streaming deve ser próximo de 2/3 do input."""
        pcm24k = _sine_pcm24k(2.0, 300)
        streamed = _streaming_resample_all(pcm24k, 14400)

        input_samples = len(pcm24k) // 2   # 48000
        stream_samples = len(streamed) // 2
        expected = int(input_samples * 2 / 3)  # 32000

        assert abs(stream_samples - expected) < 300, (
            f"expected≈{expected} vs stream={stream_samples} "
            f"(diff={abs(stream_samples - expected)})"
        )

    def test_resample_pcm16_batch_unchanged(self):
        """Garante que a função batch original não foi quebrada."""
        pcm24k = _sine_pcm24k(0.5, 440)
        result = resample_pcm16(pcm24k)

        input_samples = len(pcm24k) // 2   # 12000
        output_samples = len(result) // 2   # deve ser ~8000
        expected = int(input_samples * 2 / 3)

        assert abs(output_samples - expected) < 10
        assert resample_pcm16(b"") == b""


def _sine_pcm16k(duration_s: float = 1.0, freq_hz: float = 440.0) -> bytes:
    """Gera um seno PCM16 mono 16 kHz — o formato do WAV que o ESP sobe."""
    n = int(16000 * duration_s)
    t = np.arange(n, dtype=np.float32) / 16000
    signal = 20000 * np.sin(2 * np.pi * freq_hz * t)
    return _make_pcm16_bytes(signal)


class TestResampleInput16kTo24k:
    """A entrada do RealtimeEngine (checklist 2.6): PCM16 16 kHz → 24 kHz.

    A Realtime API só aceita PCM16 24 kHz (confirmado na doc/SDK), mas o device
    grava a 16 kHz. É o caminho INVERSO do `resample_pcm16` (24k→16k do TTS),
    mesmo estilo e sem dependência nova.
    """

    def test_output_ratio_correct(self):
        """16kHz→24kHz deve produzir ~3/2 das amostras de entrada."""
        pcm16k = _sine_pcm16k(1.0, 440)
        input_samples = len(pcm16k) // 2  # 16000

        result = resample_pcm16_to_24k(pcm16k)
        output_samples = len(result) // 2

        expected = int(input_samples * 3 / 2)  # 24000
        assert abs(output_samples - expected) < 100, (
            f"output={output_samples}, expected≈{expected}"
        )

    def test_preserves_tone(self):
        """Reamostrar 16k→24k não pode destruir o sinal — mesma frequência.

        Compara o espectro dominante: um seno de 440 Hz continua sendo 440 Hz
        depois da reamostragem (só muda a taxa, não o conteúdo).
        """
        freq = 440.0
        pcm16k = _sine_pcm16k(0.5, freq)
        out = resample_pcm16_to_24k(pcm16k)

        arr = np.frombuffer(out, dtype="<i2").astype(np.float64)
        assert arr.size > 200, "saída vazia ou curta demais"

        # Bin de FFT dominante deve cair no de 440 Hz @ 24 kHz.
        spectrum = np.abs(np.fft.rfft(arr))
        peak_bin = int(spectrum[1:].argmax()) + 1  # ignora DC
        peak_freq = peak_bin * 24000 / arr.size
        assert abs(peak_freq - freq) < 30, (
            f"pico em {peak_freq:.0f} Hz, esperado ~{freq:.0f} Hz"
        )

    def test_empty_input(self):
        assert resample_pcm16_to_24k(b"") == b""


class TestStreamingResamplerTaxasParametrizaveis:
    """Engine local (item 2.7): o TTS local pode não sair a 24 kHz (Piper sai a
    22.05 kHz). As taxas do `StreamingResampler` passam a ser parâmetros, com os
    defaults de `settings` preservando o comportamento do TTS da OpenAI."""

    @staticmethod
    def _sine(rate: int, duration_s: float = 1.0, freq_hz: float = 440.0) -> bytes:
        n = int(rate * duration_s)
        t = np.arange(n, dtype=np.float32) / rate
        return _make_pcm16_bytes(20000 * np.sin(2 * np.pi * freq_hz * t))

    def _run(self, pcm: bytes, chunk: int | None, **kw) -> bytes:
        rs = StreamingResampler(**kw)
        parts = []
        step = chunk or len(pcm)
        for i in range(0, len(pcm), step):
            parts.append(rs.push(pcm[i : i + step]))
        parts.append(rs.flush())
        return b"".join(parts)

    def test_22050_para_16000_proporcao_de_amostras(self):
        pcm = self._sine(22050)
        out = self._run(pcm, None, src_rate=22050, dst_rate=16000)
        expected = 22050 * 16000 / 22050
        assert abs(len(out) // 2 - expected) < 200

    def test_22050_chunked_igual_ao_single(self):
        pcm = self._sine(22050)
        single = self._run(pcm, None, src_rate=22050, dst_rate=16000)
        chunked = self._run(pcm, 4410 * 2 + 2, src_rate=22050, dst_rate=16000)
        assert single == chunked

    def test_taxas_iguais_viram_passthrough(self):
        pcm = self._sine(16000, 0.1)
        rs = StreamingResampler(src_rate=16000, dst_rate=16000)
        assert rs.push(pcm) == pcm
        assert rs.flush() == b""

    def test_default_continua_24k_para_16k(self):
        pcm = _sine_pcm24k(1.0)
        assert self._run(pcm, None) == self._run(
            pcm, None, src_rate=24000, dst_rate=16000
        )
