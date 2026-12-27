"""O medidor inteiro com VAD e detector de fim de fala de verdade, sem rede."""
import asyncio
import shutil
import subprocess
import time

import numpy as np
import pytest
from livekit.agents import APIStatusError, Agent, AgentSession, TurnHandlingOptions, inference, llm, stt, tts, utils
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS

from tutor.audio import TAXA, ler_wav
from tutor.comparacao import Frase, medir


class TranscricaoFalsa(stt.STT):
    def __init__(self):
        super().__init__(capabilities=stt.STTCapabilities(streaming=False, interim_results=False))

    async def _recognize_impl(self, buffer, *, language=None, conn_options=None):
        return stt.SpeechEvent(
            type=stt.SpeechEventType.FINAL_TRANSCRIPT,
            alternatives=[stt.SpeechData(text="what is seven times eight?", language="en")],
        )


class FluxoFalso(llm.LLMStream):
    async def _run(self):
        self._event_ch.send_nowait(
            llm.ChatChunk(id="1", delta=llm.ChoiceDelta(role="assistant", content="Resposta."))
        )


class TextoFalso(llm.LLM):
    def chat(self, *, chat_ctx, tools=None, conn_options=DEFAULT_API_CONNECT_OPTIONS, **_):
        return FluxoFalso(self, chat_ctx=chat_ctx, tools=tools or [], conn_options=conn_options)


class FalaFalsa(tts.ChunkedStream):
    async def _run(self, saida):
        saida.initialize(
            request_id="1", sample_rate=TAXA, num_channels=1, mime_type="audio/pcm"
        )
        saida.push(np.full(int(TAXA * self._tts.segundos), 900, np.int16).tobytes())
        saida.flush()


class VozFalsa(tts.TTS):
    def __init__(self, segundos):
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=False), sample_rate=TAXA, num_channels=1
        )
        self.segundos = segundos

    def synthesize(self, text, *, conn_options=DEFAULT_API_CONNECT_OPTIONS):
        return FalaFalsa(tts=self, input_text=text, conn_options=conn_options)


def sessao_falsa(segundos_de_fala):
    return AgentSession(
        stt=TranscricaoFalsa(), llm=TextoFalso(), tts=VozFalsa(segundos_de_fala),
        turn_handling=TurnHandlingOptions(
            turn_detection=inference.TurnDetector(version="v1-mini"), interruption={"mode": "vad"}
        ),
        aec_warmup_duration=None,
    )


@pytest.fixture(scope="session")
def pergunta(tmp_path_factory):
    """Uma frase sintetizada pela voz do Windows, só para o VAD ouvir fala de verdade."""
    if not shutil.which("powershell"):
        pytest.skip("precisa da voz do Windows")
    destino = tmp_path_factory.mktemp("voz") / "p.wav"
    formato = f"New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo({TAXA},16,1)"
    subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Add-Type -AssemblyName System.Speech;"
         "$v = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
         f"$v.SetOutputToWaveFile('{destino}', ({formato}));"
         "$v.Speak('What is seven times eight?'); $v.Dispose()"],
        check=True,
    )
    return ler_wav(destino)


async def test_mede_espera_e_acerto_de_uma_frase(pergunta):
    async with utils.http_context.open():
        r = await medir(
            sessao_falsa(0.5), Agent(instructions="x"), [Frase("01", "?", pergunta)], None
        )
    (frase,) = r["frases"]
    assert frase["motivo"] == "ok"
    assert 0.2 < frase["espera"] < 4
    assert r["segundos"] > len(pergunta) / TAXA
    assert r["erro"] is None


async def test_mede_a_interrupcao(pergunta):
    async with utils.http_context.open():
        r = await medir(
            sessao_falsa(15), Agent(instructions="x"), [],
            (Frase("pedido", "?", pergunta), Frase("corte", "?", pergunta)), repeticoes=1,
        )
    (tempo,) = r["interrupcoes"]
    assert tempo is not None and 0.2 < tempo < 2.5


async def test_erro_do_fornecedor_encerra_a_opcao_com_o_motivo(pergunta):
    class FluxoQuebrado(llm.LLMStream):
        async def _run(self):
            raise APIStatusError("chave recusada", status_code=401, retryable=False)

    class TextoQuebrado(TextoFalso):
        def chat(self, *, chat_ctx, tools=None, conn_options=DEFAULT_API_CONNECT_OPTIONS, **_):
            return FluxoQuebrado(
                self, chat_ctx=chat_ctx, tools=tools or [], conn_options=conn_options
            )

    sessao = AgentSession(
        stt=TranscricaoFalsa(), llm=TextoQuebrado(), tts=VozFalsa(1),
        turn_handling=TurnHandlingOptions(
            turn_detection=inference.TurnDetector(version="v1-mini"), interruption={"mode": "vad"}
        ),
    )
    async with utils.http_context.open():
        r = await medir(sessao, Agent(instructions="x"), [Frase("01", "?", pergunta)], None)
    assert r["frases"][0]["motivo"] == "não respondeu"
    assert "chave recusada" in r["erro"]
