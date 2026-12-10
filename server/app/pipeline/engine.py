"""Seam `VoiceEngine`: abstrai o TURNO INTEIRO de voz atrás de um `Protocol`.

Motivação (brainstorming com o usuário em 2026-07-16, checklist 2.6): a Realtime
API da OpenAI substitui os três estágios do pipeline discreto (STT→LLM→TTS) por
um único modelo áudio↔áudio. Isolar só a etapa de LLM (`stream_reply`) não teria
valor real — a troca precisa acontecer no nível do turno. Então o servidor passa
a falar com `app.state.engine.run_turn(...)` em vez de importar `run_pipeline`
direto, e um `RealtimeEngine` futuro entra pelo mesmo `get_engine(...)`.

Aqui só existe o `DiscretePipelineEngine`, que ENVOLVE o `run_pipeline` atual sem
mudar comportamento algum. O `RealtimeEngine` fica fora de escopo (exige mudar o
protocolo WS — hoje 1 WAV completo por turno; realtime é full-duplex com VAD no
servidor — e o firmware).
"""
from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Protocol, runtime_checkable

from openai import AsyncOpenAI

from ..context.provider import ContextProvider
from ..models import DeviceConfig
from ..moderation.policy import ModerationPolicy
from .orchestrator import run_pipeline
from .providers import Providers
from .realtime import RealtimeEngine


@runtime_checkable
class VoiceEngine(Protocol):
    """Contrato de um motor de voz: um turno inteiro entra, eventos saem.

    A assinatura de `run_turn` é IDÊNTICA à do `run_pipeline` de hoje — é o que
    permite ao `DiscretePipelineEngine` ser um embrulho fino. `context_provider`
    e `moderation` são parte do contrato mas OPCIONAIS na semântica: o pipeline
    discreto os usa (RAG e portão de moderação); um `RealtimeEngine` pode não
    usá-los da mesma forma (a Realtime API tem moderação e contexto próprios).
    Eles continuam na assinatura para que o handler do WS não precise saber qual
    motor está montado.
    """

    def run_turn(
        self,
        client: AsyncOpenAI,
        device_id: str,
        wav_bytes: bytes,
        config: DeviceConfig,
        context_provider: ContextProvider,
        moderation: ModerationPolicy,
        history: list[dict[str, str]],
    ) -> AsyncIterator[dict]:
        ...


class DiscretePipelineEngine:
    """Motor de voz padrão: embrulha o `run_pipeline` sem alterar comportamento.

    Não reimplementa nada — delega ao orquestrador existente e apenas repassa os
    eventos. O `try/finally` com `await inner.aclose()` NÃO é decoração: um
    `async for` não fecha sozinho o iterador de origem quando o consumidor
    abandona o gerador de fora (o `GeneratorExit` do `aclose()` do `run_turn`
    interrompe o laço sem tocar o `inner`). Sem o fechamento explícito, o
    `finally` do `run_pipeline` que cancela a task de moderação
    (orchestrator.py:278-282) só rodaria na coleta de lixo — não-determinístico.
    Fechando o `inner` na mão, a propagação do `aclose`/`GeneratorExit` continua
    disparando o cancelamento na hora, como acontecia sem o embrulho.
    """

    async def run_turn(
        self,
        client: AsyncOpenAI,
        device_id: str,
        wav_bytes: bytes,
        config: DeviceConfig,
        context_provider: ContextProvider,
        moderation: ModerationPolicy,
        history: list[dict[str, str]],
    ) -> AsyncIterator[dict]:
        inner = run_pipeline(
            Providers.openai(client),
            device_id,
            wav_bytes,
            config,
            context_provider,
            moderation,
            history,
        )
        try:
            async for ev in inner:
                yield ev
        finally:
            await inner.aclose()


def get_engine(name: str) -> VoiceEngine:
    """Resolve o motor de voz pelo nome (campo `voice_engine` do Settings/device).

    `"discrete"` → `DiscretePipelineEngine`; `"realtime"` → `RealtimeEngine`.
    Nome desconhecido levanta erro na subida (não cai em default silencioso): um
    typo tem que derrubar o boot, não trocar o comportamento de voz por baixo dos
    panos.
    """
    if name == "discrete":
        return DiscretePipelineEngine()
    if name == "realtime":
        return RealtimeEngine()
    raise ValueError(
        f"voice_engine desconhecido: {name!r} (esperado 'discrete' ou 'realtime')"
    )
