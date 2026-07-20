"""Testes do seam `VoiceEngine` (checklist 2.6).

O seam existe para, no futuro, trocar o pipeline discreto (STT→LLM→TTS) pelo
modo Realtime da OpenAI sem reescrever o servidor. Aqui provamos só o que o
seam promete HOJE: a fábrica resolve a implementação e o `DiscretePipelineEngine`
é um embrulho transparente do `run_pipeline` — em especial que ele propaga o
`aclose()`/`GeneratorExit` até o `finally` que cancela a task de moderação
(orchestrator.py:278-282). Se o embrulho engolir esse fechamento, a moderação
sobrevive ao turno e vira um leak — este é o ponto delicado.
"""
from __future__ import annotations

import asyncio

import pytest
from fakes import FakeClient, FakeContext, FakeModeration

from app.models import DeviceConfig
from app.moderation.policy import ModerationPolicy, ModerationVerdict
from app.pipeline.engine import (
    DiscretePipelineEngine,
    VoiceEngine,
    get_engine,
)


def test_get_engine_discrete_devolve_discrete_pipeline_engine():
    engine = get_engine("discrete")
    assert isinstance(engine, DiscretePipelineEngine)
    # E satisfaz o Protocol (checagem estrutural em runtime).
    assert isinstance(engine, VoiceEngine)


def test_get_engine_nome_desconhecido_levanta_erro_alto_e_claro():
    with pytest.raises(ValueError) as exc:
        get_engine("inexistente")
    # Erro claro na subida, não default silencioso: o nome ruim aparece.
    assert "inexistente" in str(exc.value)


class _ModeracaoQueRegistraCancelamento(ModerationPolicy):
    """Moderação lenta que anota se seu `check` foi cancelado no meio.

    É o sensor do teste de propagação de `aclose`: se o embrulho fechar o
    `run_pipeline`, o `finally` do orquestrador cancela esta task e o
    `CancelledError` cai aqui dentro."""

    def __init__(self, delay: float = 5.0):
        self._delay = delay
        self.started = False
        self.cancelled = False

    async def check(self, text: str, level: str) -> ModerationVerdict:
        self.started = True
        try:
            await asyncio.sleep(self._delay)
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        return ModerationVerdict(blocked=False, reason="")


def test_aclose_no_embrulho_cancela_a_task_de_moderacao():
    async def _drive() -> _ModeracaoQueRegistraCancelamento:
        # Moderação BEM mais lenta que o LLM: o turno trava no portão de saída
        # (orchestrator._gate) esperando o veredito. Aí a task de moderação já
        # está rodando e pendente — o estado em que o cancelamento importa.
        client = FakeClient()
        mod = _ModeracaoQueRegistraCancelamento(delay=5.0)
        gen = DiscretePipelineEngine().run_turn(
            client,
            "dev-teste",
            b"RIFF" + b"\x00" * 32000,
            DeviceConfig(voice="marin", persona="teste", moderation_level="kids"),
            FakeContext(),
            mod,
            [],
        )

        async def _consumir() -> None:
            async for _ev in gen:
                pass

        tarefa = asyncio.create_task(_consumir())
        # Espaço para o turno correr até travar no portão de moderação.
        await asyncio.sleep(0.1)
        assert mod.started, "a moderação nem chegou a rodar"
        assert not tarefa.done(), "o turno devia estar travado esperando o veredito"

        # O consumidor abandona o gerador no meio (ex.: device desconectou).
        tarefa.cancel()
        try:
            await tarefa
        except asyncio.CancelledError:
            pass
        # E fecha o gerador — o embrulho tem que propagar o aclose até o
        # `finally` do run_pipeline, que cancela a task de moderação.
        await gen.aclose()
        # Deixa o loop entregar o CancelledError à moderação suspensa no sleep.
        await asyncio.sleep(0.05)
        return mod

    mod = asyncio.run(_drive())
    assert mod.cancelled, (
        "a task de moderação não foi cancelada ao abandonar o gerador — o "
        "embrulho engoliu o aclose/GeneratorExit em vez de propagá-lo"
    )
