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

import re
from collections.abc import AsyncIterator
from typing import Protocol, runtime_checkable

from openai import AsyncOpenAI

from ..config import settings
from ..context.provider import ContextProvider
from ..models import DeviceConfig
from ..moderation.policy import LlamaGuardModerationPolicy, ModerationPolicy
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


# Vozes do Kokoro seguem o padrão <idioma><gênero>_<nome>: pf_dora, pm_alex,
# af_heart... Qualquer outra (ex.: "marin", o default da OpenAI) não existe no
# TTS local e cai na voz local configurada, em vez de virar erro no meio do turno.
_KOKORO_VOICE = re.compile(r"^[a-z][fm]_[a-z0-9]+$")


def resolve_local_voice(voice: str) -> str:
    """Voz da config do device → voz que o TTS local conhece."""
    if voice and _KOKORO_VOICE.match(voice):
        return voice
    return settings.local_tts_voice


def _local_providers_from_settings() -> Providers:
    """Um `AsyncOpenAI` por serviço local. São só clientes HTTP: construir não
    abre conexão nenhuma, e um serviço fora do ar só aparece como erro no turno
    (que vira `error` + `done`, como qualquer falha do pipeline)."""

    def _client(base_url: str) -> AsyncOpenAI:
        # A api_key é obrigatória na construção do SDK mas ignorada pelos
        # serviços locais. Nunca é a chave da OpenAI.
        # max_retries=0: em localhost um retry só repete a inferência que falhou
        # (o SDK tenta 2x a mais por padrão, triplicando o turno com erro).
        return AsyncOpenAI(base_url=base_url, api_key="local", max_retries=0)

    return Providers(
        stt_client=_client(settings.local_stt_base_url),
        llm_client=_client(settings.local_llm_base_url),
        tts_client=_client(settings.local_tts_base_url),
        stt_model=settings.local_stt_model,
        stt_language=settings.local_stt_language or None,
        llm_model=settings.local_llm_model,
        llm_extra_body=settings.local_llm_extra_body or None,
        tts_model=settings.local_tts_model,
        tts_rate=settings.local_tts_sample_rate,
        resolve_voice=resolve_local_voice,
        log_costs=False,
    )


class LocalEngine:
    """Engine "local" (item 2.7): o pipeline discreto inteiro sem terceiros.

    STT, LLM e TTS vão para serviços em localhost (ver `config.py`, `local_*`),
    e a moderação é o Llama Guard no Ollama. Mantém a assinatura de
    `VoiceEngine.run_turn` para o `ws/voice.py` não precisar saber qual engine
    está montado, mas IGNORA o `client` e a `moderation` recebidos, que são os
    da OpenAI. Esse é o ponto da versão offline: nenhum byte sai do PC.

    `providers`/`moderation` são injetáveis para os testes. O default monta os
    dois a partir de `settings` **no primeiro uso**, não no boot. Cada
    `AsyncOpenAI` cria um `httpx.AsyncClient` com contexto SSL (~0,3 s cada), e
    o servidor monta todos os engines a cada subida, inclusive em cada
    `TestClient` dos testes, mesmo quando nenhum device usa o `local`.
    """

    def __init__(
        self,
        providers: Providers | None = None,
        moderation: ModerationPolicy | None = None,
    ) -> None:
        self._providers = providers
        self._moderation = moderation

    @property
    def providers(self) -> Providers:
        if self._providers is None:
            self._providers = _local_providers_from_settings()
        return self._providers

    @property
    def moderation(self) -> ModerationPolicy:
        if self._moderation is None:
            self._moderation = LlamaGuardModerationPolicy(
                self.providers.llm_client, settings.local_moderation_model
            )
        return self._moderation

    async def run_turn(
        self,
        client: AsyncOpenAI,  # noqa: ARG002 — da OpenAI, ignorado de propósito
        device_id: str,
        wav_bytes: bytes,
        config: DeviceConfig,
        context_provider: ContextProvider,
        moderation: ModerationPolicy,  # noqa: ARG002 — idem
        history: list[dict[str, str]],
    ) -> AsyncIterator[dict]:
        inner = run_pipeline(
            self.providers,
            device_id,
            wav_bytes,
            config,
            context_provider,
            self.moderation,
            history,
        )
        try:
            async for ev in inner:
                yield ev
        finally:
            await inner.aclose()  # mesmo motivo do DiscretePipelineEngine

    async def close_all(self) -> None:
        """Fecha os clients HTTP locais no shutdown (chamado pelo lifespan)."""
        if self._providers is None:
            return  # nunca usado: nada foi aberto
        seen: set[int] = set()
        for c in (
            self.providers.stt_client,
            self.providers.llm_client,
            self.providers.tts_client,
        ):
            close = getattr(c, "close", None)
            if close is not None and id(c) not in seen:
                seen.add(id(c))
                await close()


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
    if name == "local":
        return LocalEngine()
    raise ValueError(
        f"voice_engine desconhecido: {name!r} "
        "(esperado 'discrete', 'realtime' ou 'local')"
    )
