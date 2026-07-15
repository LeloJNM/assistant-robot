"""Fatiador de frases para streaming de TTS.

Acumula tokens da LLM e emite uma frase assim que fecha em pontuação forte,
para que o TTS da 1ª frase comece enquanto a LLM ainda gera as próximas
(reduz o time-to-first-audio).
"""
from __future__ import annotations

_SENTENCE_ENDINGS = ".!?…\n"
_MIN_SENTENCE_CHARS = 12  # evita fatiar em abreviações/números muito curtos


class SentenceAccumulator:
    def __init__(self, min_chars: int = _MIN_SENTENCE_CHARS):
        self._buf = ""
        self._min_chars = min_chars

    def push(self, token: str) -> list[str]:
        """Adiciona um token; devolve as frases completas prontas (pode ser vazio)."""
        self._buf += token
        out: list[str] = []
        while True:
            idx = self._first_boundary(self._buf)
            if idx is None:
                break
            sentence = self._buf[: idx + 1].strip()
            self._buf = self._buf[idx + 1 :]
            if sentence:
                out.append(sentence)
        return out

    def flush(self) -> str | None:
        """Devolve o resto não terminado em pontuação (fim do stream)."""
        rest = self._buf.strip()
        self._buf = ""
        return rest or None

    def _first_boundary(self, text: str) -> int | None:
        for i, ch in enumerate(text):
            if ch in _SENTENCE_ENDINGS and i + 1 >= self._min_chars:
                return i
        return None
