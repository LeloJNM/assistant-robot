"""Contrato de eventos do orquestrador — o que net.cpp espera ver no fio.

Fixado antes de desacoplar o TTS do consumo do LLM (Etapa 2(b) do checklist
2.2). Aquela mudança troca o laço aninhado por produtor/consumidor com filas, o
que reordena o TRABALHO mas não pode reordenar a SAÍDA: o firmware trata
tts_start/BINARY/tts_done como uma sequência por frase (net.cpp:214-291) e
`done` como o fim do ciclo.

Desde o checklist 2.6 estes eventos são drenados via `DiscretePipelineEngine.
run_turn` (o embrulho do `run_pipeline` no seam `VoiceEngine`), não do
`run_pipeline` direto: a MESMA sequência de eventos aqui é a prova de que o
embrulho não reordena nem perde nada.
"""
from __future__ import annotations

import asyncio

from fakes import FakeClient, FakeContext, FakeModeration, collect, event_types

from app.models import DeviceConfig
from app.pipeline.engine import DiscretePipelineEngine

# Três frases fechadas, todas acima de _MIN_SENTENCE_CHARS (sentences.py), para
# o turno ter mesmo mais de um bloco de TTS — é entre eles que a implementação
# antiga deixava o stream do LLM parado.
_TOKENS = [
    "Claro", ", ", "posso", " ajudar", " com", " isso", ". ",
    "Vamos", " começar", " pelo", " começo", ". ",
    "Qual", " parte", " ficou", " confusa", "?",
]


def _run(**kw) -> list[dict]:
    client = FakeClient(tokens=_TOKENS, **kw)
    events = asyncio.run(
        collect(
            DiscretePipelineEngine().run_turn(
                client,
                "dev-teste",
                b"RIFF" + b"\x00" * 32000,
                DeviceConfig(voice="marin", persona="teste", moderation_level="kids"),
                FakeContext(),
                FakeModeration(),
                [],
            )
        )
    )
    return events, client


def test_cada_frase_emite_tts_start_depois_binary_depois_tts_done():
    events, client = _run()
    types = event_types(events)

    assert client.spoken, "nenhuma frase chegou ao TTS"
    assert types.count("tts_start") == len(client.spoken)
    assert types.count("tts_done") == types.count("tts_start")

    # Percorre a sequência conferindo o ciclo de cada frase.
    open_sentence = False
    pcm_na_frase = 0
    for t in types:
        if t == "tts_start":
            assert not open_sentence, "tts_start dentro de uma frase ainda aberta"
            open_sentence, pcm_na_frase = True, 0
        elif t == "pcm":
            assert open_sentence, "BINARY fora de um par tts_start/tts_done"
            pcm_na_frase += 1
        elif t == "tts_done":
            assert open_sentence, "tts_done sem tts_start"
            assert pcm_na_frase > 0, "frase fechou sem nenhum BINARY"
            open_sentence = False
    assert not open_sentence, "turno terminou com uma frase aberta"


def test_done_e_o_ultimo_evento_e_aparece_uma_vez_so():
    events, _ = _run()
    types = event_types(events)

    assert types[-1] == "done"
    assert types.count("done") == 1


def test_llm_termina_sem_esperar_o_tts_das_frases_anteriores():
    """O desacoplamento em si (Etapa 2(b)).

    Com o TTS lento e o LLM rápido, a geração tem que se esgotar ANTES de a
    última frase entrar em síntese. Na implementação antiga o `_speak` da frase
    N rodava dentro do laço de tokens, então o stream do LLM só terminava
    depois do TTS da penúltima frase — e este teste falha.
    """
    events, client = _run(tts_delay=0.15)

    assert len(client.spoken) >= 2, "o turno precisa de mais de uma frase"
    llm_fim = client.chat.completions.finished_at
    ultimo_tts = client.audio.speech.call_times[-1]

    assert llm_fim is not None, "o stream do LLM nem chegou ao fim"
    assert llm_fim < ultimo_tts, (
        "o LLM só terminou depois do TTS da frase anterior — a geração "
        "continua presa atrás da síntese"
    )


def test_texto_falado_reconstroi_a_resposta_do_llm():
    """Nenhuma frase pode se perder nem sair duplicada na travessia da fila."""
    events, client = _run()

    falado = "".join(client.spoken)
    tokens = [ev["data"]["token"] for ev in events if ev["kind"] == "text"
              and ev["data"]["type"] == "token"]
    resposta = "".join(tokens)

    # O acumulador de frases faz .strip() nas bordas, então comparamos sem espaços.
    assert falado.replace(" ", "") == resposta.replace(" ", "")
