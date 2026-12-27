"""Fornecedores de mentira para os testes. Nenhum usa a rede."""
import numpy as np
from livekit.agents import llm, stt, tts
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS

from tutor.audio import TAXA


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
