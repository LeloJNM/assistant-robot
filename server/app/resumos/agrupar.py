"""Junta perguntas parecidas sem IA: o servidor não manda pergunta de aluno a ninguém.

Duas perguntas contam como uma quando têm os mesmos números, na mesma ordem, e a maior
parte das palavras que importam em comum.
"""
from __future__ import annotations

import re
import unicodedata

_PARECIDO = 0.6  # fração das palavras em comum

_NUMEROS = {n: str(i) for i, n in enumerate(
    "zero _ dois tres quatro cinco seis sete oito nove dez onze doze treze catorze quinze "
    "dezesseis dezessete dezoito dezenove vinte".split()
)} | {"duas": "2", "quatorze": "14", "trinta": "30", "quarenta": "40", "cinquenta": "50", "cem": "100"}
_SEM_PESO = set(
    "a o as os um uma uns umas de do da dos das em no na nos nas e que qual quais quanto quanta "
    "quantos quantas como por porque pra para com sao foi ser se eu voce me explica explique".split()
)
_IGUAIS = {"multiplicado": "vezes", "dividir": "dividido", "somar": "mais", "somado": "mais"}


def _sem_acento(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto.lower()) if not unicodedata.combining(c))


def _raiz(palavra: str) -> str:
    """Tira o plural mais comum: frações/fração, plantas/planta."""
    if palavra.endswith("oes"):
        return palavra[:-3] + "ao"
    return palavra[:-1] if len(palavra) > 3 and palavra.endswith("s") and palavra != "vezes" else palavra


def _partes(texto: str) -> tuple[list[str], frozenset[str]]:
    texto = re.sub(r"(?<=\d)\s*[x×*]\s*(?=\d)", " vezes ", _sem_acento(texto))
    texto = re.sub(r"(?<=\d)\s*\+\s*(?=\d)", " mais ", texto)
    texto = re.sub(r"(?<=\d)\s*[-−]\s*(?=\d)", " menos ", texto)
    texto = re.sub(r"(?<=\d)\s*[/÷]\s*(?=\d)", " dividido ", texto)
    numeros, palavras = [], set()
    for p in re.findall(r"\w+", texto):
        p = _NUMEROS.get(p, p)
        if p.isdigit():
            numeros.append(p)
        elif p not in _SEM_PESO:
            palavras.add(_raiz(_IGUAIS.get(p, p)))
    return numeros, frozenset(palavras)


def _parecidas(a, b) -> bool:
    if a[0] != b[0]:
        return False
    todas = a[1] | b[1]
    return not todas or len(a[1] & b[1]) / len(todas) >= _PARECIDO


def parecidas(a: str, b: str) -> bool:
    return _parecidas(_partes(a), _partes(b))


def agrupar(textos: list[str]) -> list[list[int]]:
    """Índices de cada grupo, na ordem em que apareceram."""
    grupos: list[tuple[tuple, list[int]]] = []
    for i, texto in enumerate(textos):
        partes = _partes(texto)
        for modelo, indices in grupos:
            if _parecidas(modelo, partes):
                indices.append(i)
                break
        else:
            grupos.append((partes, [i]))
    return [indices for _, indices in grupos]
