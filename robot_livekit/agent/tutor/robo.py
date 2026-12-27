"""Encaixa o professor nos dois tipos de opção de voz do LiveKit.

- `TextoDoTutor` embrulha o modelo de texto. Serve quando a resposta sai de um texto nosso:
  base, local, qwen-flash e fish.
- `AgenteQueOuveEFala` serve ao modelo único (gemini): o LiveKit decide o fim da fala, a
  orientação é escolhida e só então o modelo é autorizado a responder.
"""
from __future__ import annotations

import asyncio
import dataclasses
import logging
from collections.abc import Awaitable, Callable

from livekit.agents import Agent, AgentSession, StopResponse, llm
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS

from .professor import Orientacao, Professor

logger = logging.getLogger("tutor")

AoDecidir = Callable[[Orientacao], None]

# Segundos sem fala antes de o robô responder: o mínimo, e o máximo quando a frase parece incompleta.
ESPERA_NORMAL = {"min_delay": 0.3, "max_delay": 2.5}
ESPERA_NA_PROVA = {"min_delay": 1.5, "max_delay": 6.0}
# Na fala inteira, é esta pausa que manda o áudio para a transcrição.
PAUSA_NORMAL, PAUSA_NA_PROVA = 0.6, 1.5


def _historico(itens, bloqueadas: set[str]) -> list[dict[str, str]]:
    return [
        {"role": m.role, "content": m.text_content or ""}
        for m in itens
        if m.type == "message" and m.role in ("user", "assistant") and m.text_content not in bloqueadas
    ]


class TextoDoTutor(llm.LLM):
    def __init__(self, modelo: llm.LLM, professor: Professor, ao_decidir: AoDecidir) -> None:
        super().__init__()
        self.por_dentro, self.professor, self.ao_decidir = modelo, professor, ao_decidir

    @property
    def model(self) -> str:
        return self.por_dentro.model

    @property
    def provider(self) -> str:
        return self.por_dentro.provider

    def prewarm(self, **kwargs) -> None:
        self.por_dentro.prewarm(**kwargs)

    async def aclose(self) -> None:
        await self.por_dentro.aclose()

    def chat(self, *, chat_ctx, tools=None, conn_options=DEFAULT_API_CONNECT_OPTIONS, **opcoes):
        return _Resposta(self, chat_ctx, tools or [], conn_options, opcoes)


class _Resposta(llm.LLMStream):
    def __init__(self, tutor: TextoDoTutor, chat_ctx, tools, conn_options, opcoes) -> None:
        self._opcoes, self._conexao = opcoes, conn_options
        # As novas tentativas ficam com o modelo de dentro; repetir aqui multiplicaria.
        super().__init__(
            tutor, chat_ctx=chat_ctx, tools=tools,
            conn_options=dataclasses.replace(conn_options, max_retry=0),
        )

    async def _run(self) -> None:
        tutor: TextoDoTutor = self._llm
        itens = list(self._chat_ctx.items)
        conversa = [m for m in itens if m.type == "message" and m.role in ("user", "assistant")]
        if conversa and conversa[-1].role == "user":
            fala = conversa[-1].text_content or ""
            orientacao = await tutor.professor.turno(
                fala,
                _historico(conversa[:-1], tutor.professor.falas_bloqueadas),
                numero=sum(m.role == "user" for m in conversa),
            )
            tutor.ao_decidir(orientacao)
            if orientacao.dizer:
                self._event_ch.send_nowait(llm.ChatChunk(
                    id="tutor", delta=llm.ChoiceDelta(role="assistant", content=orientacao.dizer)
                ))
                return
            itens = _com_orientacao(itens, orientacao.instrucao, tutor.professor.falas_bloqueadas)
        # Mesmo tipo de contexto: o do qwen-flash sabe mandar a fala em áudio.
        contexto = type(self._chat_ctx)(itens)
        async with tutor.por_dentro.chat(
            chat_ctx=contexto, tools=self._tools, conn_options=self._conexao, **self._opcoes
        ) as resposta:
            async for pedaco in resposta:
                self._event_ch.send_nowait(pedaco)


def _com_orientacao(itens: list, instrucao: str, bloqueadas: set[str]) -> list:
    """Põe a orientação na mensagem de sistema do começo: há modelos que só aceitam ela ali."""
    itens = [
        m for m in itens
        if not (m.type == "message" and m.role == "user" and m.text_content in bloqueadas)
    ]
    orientacao = f"ORIENTAÇÃO DO TURNO: {instrucao}"
    for i, m in enumerate(itens):
        if m.type == "message" and m.role == "system":
            itens[i] = llm.ChatMessage(
                id=m.id, role="system", content=[f"{m.text_content}\n\n{orientacao}"],
                created_at=m.created_at,
            )
            return itens
    return [llm.ChatMessage(role="system", content=[orientacao], created_at=0.0), *itens]


class AgenteQueOuveEFala(Agent):
    def __init__(self, *, professor: Professor, ao_decidir: AoDecidir, **kwargs) -> None:
        super().__init__(**kwargs)
        self._professor, self._ao_decidir = professor, ao_decidir

    async def on_user_turn_completed(self, turn_ctx, new_message) -> None:
        orientacao = await self._professor.turno(
            new_message.text_content or "",
            _historico(self.session.history.items, self._professor.falas_bloqueadas),
        )
        self._ao_decidir(orientacao)
        self.session.generate_reply(instructions=orientacao.instrucao or (
            f"Diga exatamente isto, sem acrescentar nada: {orientacao.dizer}"
        ))
        raise StopResponse()  # a resposta sem orientação não sai


def ajustar_espera(sessao: AgentSession, vad=None) -> AoDecidir:
    """Na prova oral, espera mais antes de achar que a criança terminou."""

    def ao_decidir(orientacao: Orientacao) -> None:
        na_prova = orientacao.estado.esperar_mais
        sessao.update_options(endpointing_opts=ESPERA_NA_PROVA if na_prova else ESPERA_NORMAL)
        if vad is not None:
            vad.update_options(min_silence_duration=PAUSA_NA_PROVA if na_prova else PAUSA_NORMAL)

    return ao_decidir


_OLHOS = {"listening": "ouvindo", "thinking": "pensando", "speaking": "falando"}


def acompanhar_olhos(sessao: AgentSession, avisar: Callable[[str], None]) -> None:
    """Avisa "ouvindo", "pensando" ou "falando". Numa pausa da criança continua "ouvindo"."""

    def mudou(ev) -> None:
        if estado := _OLHOS.get(ev.new_state):
            avisar(estado)

    sessao.on("agent_state_changed", mudou)


def mostrar_olhos(sessao: AgentSession, publicar: Callable[[str], Awaitable[None]]) -> asyncio.Task:
    """Publica os estados em ordem: um de cada vez, na ordem em que aconteceram."""
    fila: asyncio.Queue[str] = asyncio.Queue()
    acompanhar_olhos(sessao, fila.put_nowait)

    async def enviar() -> None:
        while True:
            try:
                await publicar(await fila.get())
            except Exception as erro:
                logger.warning("os olhos não receberam o estado: %s", type(erro).__name__)

    return asyncio.create_task(enviar())


def encerrar_no_silencio(sessao: AgentSession, encerrar: Callable[[], None]) -> None:
    """Chama `encerrar` depois de 60 s sem ninguém falar (`user_away_timeout` da sessão)."""
    sessao.on("user_state_changed", lambda ev: encerrar() if ev.new_state == "away" else None)
