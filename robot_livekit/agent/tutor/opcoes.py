"""Monta a sessão de cada opção de voz. Só este arquivo sabe qual fornecedor é qual."""
from __future__ import annotations

import os

from livekit.agents import Agent, AgentSession, TurnHandlingOptions, inference
from livekit.plugins import fishaudio, google, openai

from . import config
from .qwen_flash import AgenteOmniFlash

IDIOMA = "pt"
SILENCIO_QUE_ENCERRA = 60.0  # s


def transcricao(modelo: str) -> openai.STT:
    # O idioma aqui também ajusta o detector de fim de fala, que lê a língua do texto.
    ao_vivo = modelo != "gpt-transcribe"
    return openai.STT(model=modelo, language=IDIOMA, use_realtime=ao_vivo)


def _voz() -> openai.TTS:
    return openai.TTS(model=config.modelo_de_voz(), voice=config.VOZ, response_format="pcm")


def _turnos_locais(**extra) -> TurnHandlingOptions:
    return TurnHandlingOptions(
        turn_detection=inference.TurnDetector(version="v1-mini"),
        # "adaptive" chamaria a nuvem do LiveKit; aqui tudo roda no notebook.
        interruption={"mode": "vad"},
        **extra,
    )


def montar(opcao: str, *, aquecimento_do_eco: float | None = None) -> tuple[AgentSession, Agent]:
    """Devolve a sessão e o agente da opção, prontos para receber entrada e saída de áudio.

    `aquecimento_do_eco`: segundos do começo em que o robô ignora interrupções,
    enquanto o cancelamento de eco se ajusta. Só faz sentido com alto-falante real.
    """
    comum = {
        "user_away_timeout": SILENCIO_QUE_ENCERRA,
        "aec_warmup_duration": aquecimento_do_eco,
    }
    agente = Agent(instructions=config.PERSONA + config.REGRA_DE_FALA)

    if opcao == "base":
        sessao = AgentSession(
            stt=transcricao(config.modelo_de_transcricao()),
            llm=openai.LLM(model=config.modelo_de_texto()),
            tts=_voz(),
            turn_handling=_turnos_locais(),
            **comum,
        )
    elif opcao == "fish":
        sessao = AgentSession(
            llm=fishaudio.realtime.ConverseModel(
                llm=openai.LLM(model=config.modelo_de_texto()), language=IDIOMA
            ),
            turn_handling=TurnHandlingOptions(turn_detection="realtime_llm"),
            **comum,
        )
    elif opcao == "gemini":
        sessao = AgentSession(
            llm=google.realtime.RealtimeModel(model="gemini-live-1", language="pt-BR"),
            turn_handling=TurnHandlingOptions(turn_detection="realtime_llm"),
            **comum,
        )
    elif opcao == "qwen-flash":
        workspace = os.environ["DASHSCOPE_WORKSPACE_ID"]
        sessao = AgentSession(
            # Transcrição barata em paralelo: serve à moderação e ao detector.
            stt=transcricao("gpt-transcribe"),
            llm=openai.LLM(
                model="qwen3.8-omni-flash",
                api_key=os.environ["DASHSCOPE_API_KEY"],
                base_url=f"https://{workspace}.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1",
                reasoning_effort="none",
            ),
            tts=_voz(),
            # A resposta adiantada sairia antes de o áudio da pergunta estar completo.
            turn_handling=_turnos_locais(preemptive_generation={"enabled": False}),
            **comum,
        )
        agente = AgenteOmniFlash(instructions=agente.instructions)
    else:
        raise ValueError(f"opção desconhecida: {opcao}")
    return sessao, agente
