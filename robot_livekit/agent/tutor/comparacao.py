"""Toca as frases gravadas para uma opção de voz e mede o que uma pessoa perceberia."""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
from livekit.agents import Agent, AgentSession

from .audio import TAXA, EntradaDeArquivo, SaidaMedida, limites_da_fala, ler_wav
from .avaliacao import LIMITE_DE_ESPERA, avaliar_fim_de_fala, avaliar_interrupcao

_FOLGA = 2.0  # s além do limite, para registrar também quem respondeu tarde
_FALA_ANTES_DO_CORTE = 2.5  # s de fala do robô antes de ser interrompido
_FALA_MAXIMA = 60.0  # s


@dataclass
class Frase:
    id: str
    texto: str
    pcm: np.ndarray


def carregar_frases(pasta: Path) -> tuple[list[Frase], tuple[Frase, Frase]]:
    lista = json.loads((Path(__file__).parent / "frases.json").read_text(encoding="utf-8"))
    ler = lambda f: Frase(f["id"], f["texto"], ler_wav(pasta / f"{f['id']}.wav"))  # noqa: E731
    pedido, corte = (ler(f) for f in lista["interrupcao"])
    return [ler(f) for f in lista["frases"]], (pedido, corte)


async def medir(
    sessao: AgentSession,
    agente: Agent,
    frases: list[Frase],
    interrupcao: tuple[Frase, Frase] | None,
    *,
    repeticoes: int = 3,
    avisar=lambda texto: None,
) -> dict:
    entrada, saida = EntradaDeArquivo(), SaidaMedida()
    erros: list[str] = []
    fechou = asyncio.Event()
    dialogo: list[dict] = []
    tocadas: list[tuple[float, np.ndarray]] = []

    def anotar_item(ev) -> None:
        if getattr(ev.item, "type", "") == "message":
            dialogo.append({"quem": ev.item.role, "texto": ev.item.text_content})

    sessao.on("error", lambda ev: erros.append(str(getattr(ev.error, "error", ev.error))))
    sessao.on("close", lambda ev: fechou.set())
    sessao.on("conversation_item_added", anotar_item)
    sessao.input.audio, sessao.output.audio = entrada, saida

    async def tocar(frase: Frase) -> tuple[float, float]:
        comeco, fim = limites_da_fala(frase.pcm)
        t0 = await entrada.tocar(frase.pcm)
        tocadas.append((t0, frase.pcm))
        return t0 + comeco, t0 + fim

    async def esperar(condicao, limite: float) -> bool:
        ate = time.time() + limite
        while time.time() < ate and not fechou.is_set():
            if condicao():
                return True
            await asyncio.sleep(0.02)
        return False

    async def esperar_silencio() -> None:
        calado_desde: float | None = None

        def calado() -> bool:
            nonlocal calado_desde
            ocupado = saida.falando or sessao.agent_state in ("thinking", "speaking")
            calado_desde = None if ocupado else (calado_desde or time.time())
            return calado_desde is not None and time.time() - calado_desde > 1.0

        await esperar(calado, _FALA_MAXIMA)

    inicio = time.time()
    resultado: dict = {"frases": [], "interrupcoes": []}
    try:
        await sessao.start(agente, record=False)
        await asyncio.sleep(1.5)  # conexões abertas antes da primeira frase

        for frase in frases:
            antes = len(saida.segmentos)
            _, fim = await tocar(frase)
            await asyncio.sleep(max(0.0, fim - time.time()))
            await esperar(
                lambda: any(s.inicio >= fim for s in saida.segmentos[antes:]),
                LIMITE_DE_ESPERA + _FOLGA,
            )
            await esperar_silencio()
            nota = avaliar_fim_de_fala(fim, saida.segmentos[antes:])
            resultado["frases"].append(
                {"id": frase.id, "pausa": "[pausa]" in frase.texto, **asdict(nota)}
            )
            avisar(f"{frase.id}: {nota.motivo}" + (f", {nota.espera:.1f} s" if nota.espera else ""))
            if fechou.is_set():
                break

        for _ in range(repeticoes if interrupcao and not fechou.is_set() else 0):
            pedido, corte = interrupcao
            antes = len(saida.segmentos)
            await tocar(pedido)
            comecou = await esperar(lambda: len(saida.segmentos) > antes, 20.0)
            if not comecou:
                resultado["interrupcoes"].append(None)
                continue
            await asyncio.sleep(_FALA_ANTES_DO_CORTE)
            comeco, fim = await tocar(corte)
            await asyncio.sleep(max(0.0, fim - time.time()) + 1.0)
            await esperar_silencio()
            tempo = avaliar_interrupcao(comeco, saida.segmentos[antes:])
            resultado["interrupcoes"].append(tempo)
            avisar("interrupção: " + (f"calou em {tempo:.1f} s" if tempo else "não calou"))
    except Exception as erro:  # a comparação segue com as outras opções
        erros.append(f"{type(erro).__name__}: {erro}")
    finally:
        resultado["segundos"] = time.time() - inicio
        resultado["usos"] = list(sessao.usage.model_usage)
        await sessao.aclose()

    resultado["erro"] = erros[-1] if erros else None
    resultado["dialogo"] = dialogo
    resultado["conversa"] = _montar_conversa(inicio, tocadas, saida)
    return resultado


def _montar_conversa(inicio: float, tocadas, saida: SaidaMedida) -> np.ndarray:
    """Mistura perguntas e respostas nos instantes em que aconteceram, para ouvir depois."""
    trechos = [(t, pcm) for t, pcm in tocadas]
    for segmento, partes in zip(saida.segmentos, saida.falas):
        pcm = np.concatenate(partes)
        if segmento.fim is not None:
            pcm = pcm[: int((segmento.fim - segmento.inicio) * TAXA)]
        trechos.append((segmento.inicio, pcm))
    fim = max((int((t - inicio) * TAXA) + len(p) for t, p in trechos), default=0)
    mistura = np.zeros(fim, np.int32)
    for t, pcm in trechos:
        a = max(0, int((t - inicio) * TAXA))
        mistura[a : a + len(pcm)] += pcm[: fim - a]
    return np.clip(mistura, -32768, 32767).astype(np.int16)
