"""Regras que dizem se o robô acertou o fim da fala e se parou quando interrompido.

Valem igual para as cinco opções, porque olham só o que se ouve: quando a frase
gravada terminou e quando o robô começou e parou de falar.
"""
from __future__ import annotations

from dataclasses import dataclass
from statistics import median

LIMITE_DE_ESPERA = 8.0  # s; acima disso a criança já acha que travou


@dataclass
class Segmento:
    """Um trecho contínuo de fala do robô, em segundos no mesmo relógio da frase."""

    inicio: float
    fim: float | None = None
    interrompido: bool = False


@dataclass
class Avaliacao:
    acertou: bool
    motivo: str
    espera: float | None


def avaliar_fim_de_fala(fim_da_fala: float, segmentos: list[Segmento]) -> Avaliacao:
    """Certo é ficar calado até a frase acabar, pausas incluídas, e então responder."""
    depois = [s for s in segmentos if s.inicio >= fim_da_fala]
    espera = depois[0].inicio - fim_da_fala if depois else None
    if len(depois) < len(segmentos):
        return Avaliacao(False, "cortou", espera)
    if espera is None:
        return Avaliacao(False, "não respondeu", None)
    if espera > LIMITE_DE_ESPERA:
        return Avaliacao(False, "demorou", espera)
    return Avaliacao(True, "ok", espera)


def avaliar_interrupcao(inicio_da_fala: float, segmentos: list[Segmento]) -> float | None:
    """Segundos entre a pessoa começar a falar e o robô calar; None se não calou."""
    for s in segmentos:
        if s.inicio <= inicio_da_fala and s.interrompido and s.fim and s.fim >= inicio_da_fala:
            return s.fim - inicio_da_fala
    return None


def resumir(avaliacoes: list[Avaliacao]) -> dict:
    esperas = [a.espera for a in avaliacoes if a.espera is not None]
    return {
        "acertos": sum(a.acertou for a in avaliacoes),
        "total": len(avaliacoes),
        "espera_mediana": median(esperas) if esperas else None,
        "espera_maxima": max(esperas) if esperas else None,
        "erros": [a.motivo for a in avaliacoes if not a.acertou],
    }
