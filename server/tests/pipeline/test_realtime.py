"""Testes do `RealtimeEngine` (checklist 2.6, continuação do seam VoiceEngine).

Espelham o contrato que a suíte do discreto já provou ser o que o firmware
(net.cpp) enxerga no fio: `tts_start` → PCM → `tts_done` por resposta, `done`
uma vez só, e o portão de moderação segurando qualquer áudio da resposta até o
veredito. O `RealtimeEngine` traduz os eventos da Realtime API da OpenAI para
ESSE MESMO contrato, então o device continua oblívio a qual motor rodou.

O dublê de sessão Realtime (`fakes.FakeRealtimeConnection`) tem latência
controlável por etapa — sem isso a corrida da moderação (áudio chegando antes
do veredito) não seria exercitável, a mesma lição do 2.2.
"""
from __future__ import annotations

import asyncio
import io
import wave

from fakes import (
    RTEvent,
    FakeModeration,
    FakeRealtimeClient,
    b64_pcm,
    collect,
    event_types,
    rt_script,
)

from app.models import DeviceConfig
from app.pipeline.engine import RealtimeEngine, VoiceEngine, get_engine

# Moderação bem mais lenta que a chegada dos eventos: sem isso a corrida nunca
# acontece e os testes passariam por acidente mesmo com o portão quebrado.
_SLOW_MOD = 0.30
_FAST_EVENTS = 0.01


def _wav_16k(seconds: float = 0.1) -> bytes:
    """WAV PCM16 mono 16 kHz de silêncio — o formato que o ESP sobe por turno.

    O `RealtimeEngine` de fato parseia o WAV (tira o header, reamostra 16k→24k),
    então o teste precisa de um WAV VÁLIDO, não de bytes falsos como no discreto
    (lá o STT é dublado e ignora o conteúdo)."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00" * int(16000 * seconds) * 2)
    return buf.getvalue()


def _config(**kw) -> DeviceConfig:
    base = dict(
        voice="marin",
        persona="Você é um tutor de testes.",
        moderation_level="kids",
        voice_engine="realtime",
        realtime_model="gpt-realtime-2.1-mini",
    )
    base.update(kw)
    return DeviceConfig(**base)


def _run(client, moderation, *, history=None, config=None) -> list[dict]:
    return asyncio.run(_arun(client, moderation, history=history, config=config))


async def _arun(client, moderation, *, history=None, config=None) -> list[dict]:
    return await collect(
        RealtimeEngine().run_turn(
            client,
            "dev-teste",
            _wav_16k(),
            config or _config(),
            None,  # context_provider — ignorado no realtime (fica na assinatura)
            moderation,
            history if history is not None else [],
        )
    )


# --- Seam --------------------------------------------------------------------

def test_get_engine_realtime_devolve_realtime_engine():
    engine = get_engine("realtime")
    assert isinstance(engine, RealtimeEngine)
    assert isinstance(engine, VoiceEngine)  # satisfaz o Protocol estruturalmente


# --- Sequência de eventos (paridade com test_orchestrator_events) ------------

def test_turno_emite_transcription_tts_start_pcm_tts_done_done():
    client = FakeRealtimeClient(script=rt_script(transcript="oi robo"))
    types = event_types(_run(client, FakeModeration()))

    # A transcrição da entrada é sempre mostrada (não é gated), como no discreto.
    assert "transcription" in types
    # Exatamente um par tts_start/tts_done envolvendo todo o áudio da resposta.
    assert types.count("tts_start") == 1
    assert types.count("tts_done") == 1
    # Pelo menos um frame de áudio entre eles.
    assert "pcm" in types

    # Ciclo bem-formado: tts_start abre, PCM dentro, tts_done fecha, done encerra.
    i_start = types.index("tts_start")
    i_done = types.index("tts_done")
    assert i_start < i_done
    assert all(t == "pcm" for t in types[i_start + 1 : i_done])
    assert types[i_start + 1] == "pcm", "frase fechou sem nenhum BINARY"


def test_done_e_o_ultimo_evento_e_aparece_uma_vez_so():
    client = FakeRealtimeClient(script=rt_script())
    types = event_types(_run(client, FakeModeration()))
    assert types[-1] == "done"
    assert types.count("done") == 1


def test_tokens_reconstroem_a_transcricao_da_resposta():
    reply = ("Claro", ", ", "posso", " ajudar", ".")
    client = FakeRealtimeClient(script=rt_script(reply=reply))
    events = _run(client, FakeModeration())
    tokens = [
        ev["data"]["token"]
        for ev in events
        if ev["kind"] == "text" and ev["data"]["type"] == "token"
    ]
    assert "".join(tokens) == "".join(reply)


def test_sobe_o_audio_do_usuario_e_dispara_a_resposta():
    """O turno de fato empurra o WAV: append + commit + response.create."""
    client = FakeRealtimeClient(script=rt_script())
    _run(client, FakeModeration())
    conn = client.conn
    assert conn.audio_appended, "não subiu o áudio do usuário (append)"
    assert conn.committed, "não fez commit do buffer de entrada"
    assert conn.response_created, "não pediu a resposta (response.create)"
    assert conn.model == "gpt-realtime-2.1-mini", "abriu a sessão no modelo errado"


def test_le_o_modelo_realtime_da_config_do_device():
    client = FakeRealtimeClient(script=rt_script())
    _run(client, FakeModeration(), config=_config(realtime_model="gpt-realtime-2.1"))
    assert client.conn.model == "gpt-realtime-2.1"


# --- Portão de moderação (paridade com test_orchestrator_moderation) ---------

def test_bloqueio_nao_deixa_vazar_audio_da_resposta():
    """Moderação lenta e bloqueando: nada da resposta pode virar áudio ou token.

    O áudio da Realtime chega ANTES do veredito (event_delay pequeno, mod lenta),
    e mesmo assim o portão tem que segurar tudo — só a recusa é falada.
    """
    client = FakeRealtimeClient(script=rt_script(event_delay=_FAST_EVENTS))
    moderation = FakeModeration(blocked=True, delay=_SLOW_MOD)

    events = _run(client, moderation)
    types = event_types(events)

    assert "token" not in types, f"token vazou apesar do bloqueio: {types}"
    # A resposta da Realtime nunca virou áudio: o único TTS batch é a recusa.
    assert client.spoken == [moderation.refusal_message("kids")], (
        f"TTS falou algo além da recusa: {client.spoken}"
    )
    assert types[-1] == "done"


def test_liberado_produz_a_mesma_sequencia_que_moderacao_instantanea():
    """Moderação lenta e liberando: a sequência observável não muda.

    Compara contra a MESMA execução com moderação instantânea — o portão só pode
    atrasar o início, nunca reordenar nem perder eventos.
    """
    slow = FakeRealtimeClient(script=rt_script(event_delay=_FAST_EVENTS))
    fast = FakeRealtimeClient(script=rt_script(event_delay=_FAST_EVENTS))

    slow_types = event_types(_run(slow, FakeModeration(delay=_SLOW_MOD)))
    fast_types = event_types(_run(fast, FakeModeration(delay=0.0)))

    assert slow_types == fast_types
    assert slow.spoken == fast.spoken == []


def _script_audio_before_transcription(event_delay: float = 0.01) -> list[RTEvent]:
    """Roteiro onde o áudio da resposta chega ANTES da transcrição da entrada.

    A transcrição da entrada roda de forma assíncrona na Realtime API e pode
    voltar depois de o áudio já estar saindo — então o portão precisa BUFFERIZAR
    o áudio até o veredito, não só atrasá-lo. Este é o caso que exercita o buffer.
    """
    pcm24k = b"\x00" * 14_400
    return [
        RTEvent("response.output_audio.delta", delta=b64_pcm(pcm24k), delay=event_delay),
        RTEvent("response.output_audio_transcript.delta", delta="Oi", delay=event_delay),
        RTEvent("response.output_audio.delta", delta=b64_pcm(pcm24k), delay=event_delay),
        RTEvent(
            "conversation.item.input_audio_transcription.completed",
            transcript="pergunta ruim",
            delay=event_delay,
        ),
        RTEvent("response.output_audio.delta", delta=b64_pcm(pcm24k), delay=event_delay),
        RTEvent("response.done", delay=event_delay, response=None),
    ]


def test_audio_antes_da_transcricao_bloqueado_nao_vaza():
    """Áudio chegando antes do veredito + bloqueio: NADA da resposta vaza.

    Prova que o portão bufferiza o áudio já recebido (não só atrasa o que vem
    depois) e o descarta quando a moderação bloqueia — só a recusa é falada.
    """
    client = FakeRealtimeClient(script=_script_audio_before_transcription())
    moderation = FakeModeration(blocked=True, delay=_SLOW_MOD)

    types = event_types(_run(client, moderation))
    assert "token" not in types, f"token vazou apesar do bloqueio: {types}"
    # O único áudio falado é a recusa (via TTS batch), não a resposta da Realtime.
    assert client.spoken == [moderation.refusal_message("kids")]
    assert types[-1] == "done"


def test_audio_antes_da_transcricao_liberado_igual_ao_instantaneo():
    """Mesmo roteiro (áudio antes da transcrição), liberando: sequência estável.

    Moderação lenta (bufferiza) vs instantânea (ao vivo) têm que dar a MESMA
    sequência observável — o buffer não pode reordenar nem multiplicar frames.
    """
    slow = FakeRealtimeClient(script=_script_audio_before_transcription())
    fast = FakeRealtimeClient(script=_script_audio_before_transcription())

    slow_types = event_types(_run(slow, FakeModeration(delay=_SLOW_MOD)))
    fast_types = event_types(_run(fast, FakeModeration(delay=0.0)))

    assert slow_types == fast_types
    # E é uma sequência bem-formada de áudio da resposta (não a recusa).
    assert slow.spoken == fast.spoken == []
    assert slow_types.count("tts_start") == 1
    assert slow_types.count("tts_done") == 1


# --- Propagação de `aclose` --------------------------------------------------

def test_abandonar_o_gerador_fecha_a_sessao_realtime():
    """Abandonar o turno no meio tem que FECHAR a sessão Realtime.

    Análogo ao teste de `aclose` do seam discreto: sem o fechamento, a sessão
    (uma conexão WebSocket) vazaria até a coleta de lixo. Aqui a moderação é bem
    mais lenta que os eventos, então o turno trava no portão — o estado em que o
    abandono importa.
    """

    async def _drive():
        client = FakeRealtimeClient(script=rt_script(event_delay=0.02))
        mod = FakeModeration(delay=5.0)
        gen = RealtimeEngine().run_turn(
            client,
            "dev-teste",
            _wav_16k(),
            _config(),
            None,
            mod,
            [],
        )

        async def _consumir():
            async for _ev in gen:
                pass

        tarefa = asyncio.create_task(_consumir())
        await asyncio.sleep(0.1)  # deixa correr até travar no portão
        assert not client.conn.closed, "a sessão fechou cedo demais"

        tarefa.cancel()
        try:
            await tarefa
        except asyncio.CancelledError:
            pass
        await gen.aclose()  # o run_turn tem que propagar isto até fechar a sessão
        return client.conn

    conn = asyncio.run(_drive())
    assert conn.closed, (
        "abandonar o gerador não fechou a sessão Realtime — o run_turn engoliu "
        "o aclose/GeneratorExit em vez de fechar a conexão no finally"
    )


# --- Memória multi-turno -----------------------------------------------------

def test_history_e_reinjetado_como_itens_de_texto():
    history = [
        {"role": "user", "content": "meu nome é Ana"},
        {"role": "assistant", "content": "Oi, Ana!"},
    ]
    client = FakeRealtimeClient(script=rt_script())
    _run(client, FakeModeration(), history=history)

    itens = client.conn.items_created
    assert len(itens) == 2, "history não foi re-injetado como itens de conversa"
    assert itens[0]["role"] == "user"
    assert itens[1]["role"] == "assistant"
    # Só texto — nada de re-enviar áudio antigo.
    assert itens[0]["content"][0]["type"] == "input_text"
    assert itens[1]["content"][0]["type"] == "output_text"


def test_history_cresce_com_o_turno():
    history: list[dict[str, str]] = []
    client = FakeRealtimeClient(script=rt_script(transcript="oi", reply=("Olá", "!")))
    _run(client, FakeModeration(), history=history)
    assert history[-2] == {"role": "user", "content": "oi"}
    assert history[-1] == {"role": "assistant", "content": "Olá!"}
