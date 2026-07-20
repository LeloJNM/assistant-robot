"""Invariantes do orquestrador quando a moderação sai do caminho crítico (2.2).

A mudança da Etapa 2(a) dispara o LLM logo após o STT e roda a moderação em
paralelo, com um portão na SAÍDA DE ÁUDIO. O ganho de latência é secundário
diante do risco: sem o portão, conteúdo bloqueado vaza como áudio. Por isso o
invariante é fixado nos dois sentidos — bloqueando e liberando — e sempre com a
moderação MAIS LENTA que o LLM, que é a única situação em que a corrida existe.

Desde o checklist 2.6 o turno é exercitado via `DiscretePipelineEngine.run_turn`
(o embrulho do `run_pipeline` no seam `VoiceEngine`): o invariante do portão tem
que valer igual através do embrulho.
"""
from __future__ import annotations

import asyncio

from fakes import FakeClient, FakeContext, FakeModeration, collect, event_types

from app.models import DeviceConfig
from app.pipeline.engine import DiscretePipelineEngine

# Moderação bem mais lenta que o LLM: sem isso a corrida nunca acontece e os
# testes passariam por acidente mesmo com uma implementação errada.
_SLOW_MOD = 0.30
_FAST_LLM = 0.01


def _config() -> DeviceConfig:
    return DeviceConfig(
        voice="marin",
        persona="teste",
        moderation_level="kids",
        volume=70,
    )


def _run(client, moderation) -> list[dict]:
    """Executa um turno inteiro. Síncrono de propósito: o projeto não usa
    pytest-asyncio, e `asyncio.run` por teste evita a dependência extra."""
    return asyncio.run(_arun(client, moderation))


async def _arun(client, moderation) -> list[dict]:
    return await collect(
        DiscretePipelineEngine().run_turn(
            client,
            "dev-teste",
            b"RIFF" + b"\x00" * 32000,
            _config(),
            FakeContext(),
            moderation,
            [],
        )
    )


def test_bloqueio_nao_deixa_vazar_audio_da_resposta():
    """Moderação lenta e bloqueando: nada da resposta do LLM pode ser emitido.

    O portão tem que segurar o áudio mesmo quando o LLM já terminou de gerar
    antes de o veredito chegar — que é exatamente o caso montado aqui.
    """
    client = FakeClient(llm_first_delay=_FAST_LLM)
    moderation = FakeModeration(blocked=True, delay=_SLOW_MOD)

    events = _run(client, moderation)
    types = event_types(events)

    # Nenhum token da resposta chega ao device.
    assert "token" not in types, f"token vazou apesar do bloqueio: {types}"

    # O único texto sintetizado é a recusa — a resposta do LLM nunca virou áudio.
    assert client.spoken == [moderation.refusal_message("kids")], (
        f"TTS falou algo além da recusa: {client.spoken}"
    )

    # O turno ainda termina limpo.
    assert types[-1] == "done"


def test_liberado_produz_a_mesma_sequencia_de_eventos_de_antes():
    """Moderação lenta e liberando: a sequência observável não muda.

    Compara contra a MESMA execução com moderação instantânea — o contrato do
    device (net.cpp) não pode enxergar diferença entre os dois casos.
    """
    slow = FakeClient(llm_first_delay=_FAST_LLM)
    fast = FakeClient(llm_first_delay=_FAST_LLM)

    slow_types = event_types(_run(slow, FakeModeration(delay=_SLOW_MOD)))
    fast_types = event_types(_run(fast, FakeModeration(delay=0.0)))

    assert slow_types == fast_types
    assert slow.spoken == fast.spoken


def test_llm_comeca_antes_de_a_moderacao_resolver():
    """O ganho de latência em si: a moderação sai do caminho crítico.

    Hoje (moderação em série) este teste FALHA — o LLM só começa depois do
    veredito. Depois da Etapa 2(a) ele passa, e é o que impede a mudança de ser
    revertida por engano para o caminho serial.
    """
    client = FakeClient(llm_first_delay=_FAST_LLM)
    moderation = FakeModeration(delay=_SLOW_MOD)

    _run(client, moderation)

    started = client.chat.completions.started_at
    assert started is not None, "o LLM nem chegou a ser chamado"
    assert started < moderation.resolved_at, (
        "o LLM só começou depois do veredito da moderação — ela continua no "
        "caminho crítico"
    )
