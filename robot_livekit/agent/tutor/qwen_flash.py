"""Qwen Omni Flash: o modelo ouve o áudio da pergunta e responde em texto.

O plugin da OpenAI descarta áudio nas mensagens, então aqui a fala atual entra na
última mensagem no formato que a Alibaba documenta (`input_audio` em base64). O
histórico segue em texto, para não pagar o áudio antigo de novo a cada resposta.
"""
from __future__ import annotations

import base64
import collections
import io
import time
import wave
from collections.abc import AsyncIterable

from livekit import rtc
from livekit.agents import Agent, llm

_TAXA_QWEN = 16000
_ANTES_DA_FALA = 0.5  # s guardados antes do começo detectado, para não comer a 1ª sílaba
_MAXIMO = 120.0  # s de áudio guardados por pergunta


def _wav_em_base64(quadros: list[rtc.AudioFrame]) -> str:
    reamostrador = rtc.AudioResampler(quadros[0].sample_rate, _TAXA_QWEN)
    prontos = [q for quadro in quadros for q in reamostrador.push(quadro)]
    prontos += reamostrador.flush()
    destino = io.BytesIO()
    with wave.open(destino, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(_TAXA_QWEN)
        for quadro in prontos:
            wav.writeframes(bytes(quadro.data))
    return base64.b64encode(destino.getvalue()).decode("ascii")


class ContextoComAudio(llm.ChatContext):
    """Histórico que envia em áudio a última fala do usuário."""

    def to_provider_format(self, format: str, **kwargs):
        mensagens, extra = super().to_provider_format(format=format, **kwargs)
        falas = [i for i in self.items if i.type == "message" and i.role == "user"]
        audio = [c for c in falas[-1].content if isinstance(c, llm.AudioContent)] if falas else []
        if audio:
            ultima = next(m for m in reversed(mensagens) if m["role"] == "user")
            dados = _wav_em_base64(audio[-1].frame)
            ultima["content"] = [
                {
                    "type": "input_audio",
                    "input_audio": {"data": f"data:;base64,{dados}", "format": "wav"},
                }
            ]
        return mensagens, extra


class AgenteOmniFlash(Agent):
    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._quadros: collections.deque[tuple[float, rtc.AudioFrame]] = collections.deque()
        self._inicio_da_fala: float | None = None

    async def on_enter(self) -> None:
        self.session.on("user_state_changed", self._usuario_mudou)

    async def on_exit(self) -> None:
        self.session.off("user_state_changed", self._usuario_mudou)

    def _usuario_mudou(self, ev) -> None:
        if ev.new_state == "speaking" and self._inicio_da_fala is None:
            self._inicio_da_fala = (ev.speech_timestamp or ev.created_at) - _ANTES_DA_FALA

    def stt_node(self, audio: AsyncIterable[rtc.AudioFrame], model_settings):
        async def copiar():
            async for quadro in audio:
                agora = time.time()
                self._quadros.append((agora, quadro))
                inicio = self._inicio_da_fala or agora - 2 * _ANTES_DA_FALA
                while self._quadros[0][0] < max(inicio, agora - _MAXIMO):
                    self._quadros.popleft()
                yield quadro

        return Agent.default.stt_node(self, copiar(), model_settings)

    async def on_user_turn_completed(self, turn_ctx, new_message) -> None:
        quadros = [q for _, q in self._quadros]
        self._quadros.clear()
        self._inicio_da_fala = None
        if quadros:
            new_message.content.append(llm.AudioContent(frame=quadros))

    def llm_node(self, chat_ctx, tools, model_settings):
        return Agent.default.llm_node(
            self, ContextoComAudio(chat_ctx.items), tools, model_settings
        )
