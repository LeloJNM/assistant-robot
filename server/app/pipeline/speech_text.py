"""Limpa o texto da LLM antes do TTS.

Modelos (principalmente os locais) respondem com markdown — `**negrito**`,
`*itálico*`, listas, títulos — e o TTS lê os símbolos em voz alta
("asterisco asterisco"). Aqui tiramos a marcação e deixamos só o que é falado.
"""
from __future__ import annotations

import re

_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s*", re.MULTILINE)
_BULLET = re.compile(r"^\s*[-*•+]\s+", re.MULTILINE)
_MARKS = re.compile(r"[*`~#]")
# "_" só quando marca ênfase (borda de palavra); preserva nome_completo.
_UNDERSCORE = re.compile(r"(?<!\w)_+|_+(?!\w)")
_EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF☀-➿⬀-⯿️‍]"
)
_SPACES = re.compile(r"\s+")


def clean_for_speech(text: str) -> str:
    text = _LINK.sub(r"\1", text)
    text = _HEADING.sub("", text)
    text = _BULLET.sub("", text)
    text = _MARKS.sub("", text)
    text = _UNDERSCORE.sub("", text)
    text = _EMOJI.sub("", text)
    return _SPACES.sub(" ", text).strip()
