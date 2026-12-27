import base64
import io
import wave

import numpy as np
from livekit import rtc
from livekit.agents import llm

from tutor.audio import TAXA
from tutor.qwen_flash import ContextoComAudio


def quadro(valor: int) -> rtc.AudioFrame:
    return rtc.AudioFrame(np.full(TAXA, valor, np.int16).tobytes(), TAXA, 1, TAXA)


def contexto() -> llm.ChatContext:
    ctx = llm.ChatContext.empty()
    ctx.add_message(role="system", content="persona")
    ctx.add_message(role="user", content=["pergunta antiga", llm.AudioContent(frame=[quadro(1)])])
    ctx.add_message(role="assistant", content="resposta antiga")
    ctx.add_message(role="user", content=["transcrição", llm.AudioContent(frame=[quadro(2)])])
    return ctx


def test_a_fala_atual_vai_em_audio_e_o_historico_em_texto():
    # Reenviar o áudio antigo cobraria de novo a cada resposta.
    mensagens, _ = ContextoComAudio(contexto().items).to_provider_format(format="openai")
    assert mensagens[1] == {"role": "user", "content": "pergunta antiga"}
    (parte,) = mensagens[3]["content"]
    assert parte["type"] == "input_audio" and parte["input_audio"]["format"] == "wav"
    cabecalho, dados = parte["input_audio"]["data"].split(",")
    assert cabecalho == "data:;base64"
    with wave.open(io.BytesIO(base64.b64decode(dados))) as wav:
        assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) == (16000, 1, 2)
        assert abs(wav.getnframes() - 16000) < 400


def test_sem_audio_cai_no_texto():
    ctx = llm.ChatContext.empty()
    ctx.add_message(role="user", content="só texto")
    mensagens, _ = ContextoComAudio(ctx.items).to_provider_format(format="openai")
    assert mensagens == [{"role": "user", "content": "só texto"}]
