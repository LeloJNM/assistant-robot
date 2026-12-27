"""Monta a sessão de cada opção de voz. Só este arquivo sabe qual fornecedor é qual."""
from __future__ import annotations

import os

from google.genai import types as google_types
from livekit.agents import Agent, AgentSession, TurnHandlingOptions, inference, stt
from livekit.agents import llm as agents_llm
from livekit.plugins import fishaudio, google, openai

from . import config, robo, servicos
from .fala_inteira import FalaInteira
from .professor import PEDIR_PARA_REPETIR, REGRAS, Professor
from .qwen_flash import AgenteOmniFlash

IDIOMA = "pt"
SILENCIO_QUE_ENCERRA = 60.0  # s


def transcricao(modelo: str, **conexao) -> openai.STT:
    # O idioma aqui também ajusta o detector de fim de fala, que lê a língua do texto.
    ao_vivo = modelo != "gpt-transcribe" and not conexao
    return openai.STT(model=modelo, language=IDIOMA, use_realtime=ao_vivo, **conexao)


def _conexao(s: servicos.Servico) -> dict:
    """Endereço e chave só quando não são os da OpenAI, que o plugin já lê do ambiente."""
    return {"base_url": s.url, "api_key": s.chave} if s.url else {}


def _texto(opcao: str) -> openai.LLM:
    s = servicos.servico(opcao, "texto")
    extra = {"extra_body": s.extra} if s.extra else {}
    return openai.LLM(model=s.modelo, **_conexao(s), **extra)


def _voz(opcao: str) -> openai.TTS:
    s = servicos.servico(opcao, "voz")
    return openai.TTS(
        model=s.modelo, voice=servicos.nome_da_voz(s), response_format="pcm", **_conexao(s)
    )


def _ouvido(opcao: str, vad: inference.VAD) -> stt.STT:
    s = servicos.servico(opcao, "transcricao")
    motor = transcricao(s.modelo, **_conexao(s))
    return FalaInteira(motor, vad) if s.local else motor


def _turnos_locais(**extra) -> TurnHandlingOptions:
    return TurnHandlingOptions(
        turn_detection=inference.TurnDetector(version="v1-mini"),
        # "adaptive" chamaria a nuvem do LiveKit; aqui tudo roda no notebook.
        interruption={"mode": "vad"},
        **extra,
    )


def montar(
    opcao: str, *, professor: Professor | None = None, aquecimento_do_eco: float | None = None
) -> tuple[AgentSession, Agent]:
    """Devolve a sessão e o agente da opção, prontos para receber entrada e saída de áudio.

    `professor`: liga dicas, prova oral e moderação. Sem ele, o robô só conversa, que é o
    que a comparação de vozes mede.
    `aquecimento_do_eco`: segundos do começo em que o robô ignora interrupções,
    enquanto o cancelamento de eco se ajusta. Só faz sentido com alto-falante real.
    """
    if opcao not in config.CHAVES:
        raise ValueError(f"opção desconhecida: {opcao}")
    comum = {
        "user_away_timeout": SILENCIO_QUE_ENCERRA,
        "aec_warmup_duration": aquecimento_do_eco,
    }
    instrucoes = config.PERSONA + config.REGRA_DE_FALA + (REGRAS if professor else "")
    agente = Agent(instructions=instrucoes)
    transcreve = opcao in ("base", "local", "qwen-flash") or (opcao == "gemini" and professor)
    fala_inteira = transcreve and servicos.servico(opcao, "transcricao").local
    # A fala inteira precisa de uma pausa um pouco maior que a do padrão, para não picotar.
    vad = inference.VAD(model="silero", min_silence_duration=robo.PAUSA_NORMAL) if fala_inteira else None
    if vad:
        comum["vad"] = vad

    # A decisão do professor muda a sessão, e a sessão precisa do modelo pronto antes.
    ajustes: list[robo.AoDecidir] = []

    def ao_decidir(orientacao) -> None:
        for ajuste in ajustes:
            ajuste(orientacao)

    def com_tutor(modelo: agents_llm.LLM) -> agents_llm.LLM:
        return robo.TextoDoTutor(modelo, professor, ao_decidir) if professor else modelo

    # Com o professor, a resposta espera a moderação: adiantar só repetiria chamadas.
    sem_adiantar = {"preemptive_generation": {"enabled": False}} if professor else {}

    if opcao in ("base", "local"):
        sessao = AgentSession(
            stt=_ouvido(opcao, vad),
            llm=com_tutor(_texto(opcao)),
            tts=_voz(opcao),
            turn_handling=_turnos_locais(**sem_adiantar),
            **comum,
        )
    elif opcao == "fish":
        sessao = AgentSession(
            llm=fishaudio.realtime.ConverseModel(
                llm=com_tutor(_texto(opcao)), language=IDIOMA,
                eager_turns=professor is None,
            ),
            turn_handling=TurnHandlingOptions(turn_detection="realtime_llm"),
            **comum,
        )
    elif opcao == "gemini" and professor:
        # O detector do Google responderia antes da moderação. Quem fecha o turno somos nós,
        # com uma transcrição em paralelo que serve à moderação e à análise.
        manual = google_types.RealtimeInputConfig(
            automatic_activity_detection=google_types.AutomaticActivityDetection(disabled=True)
        )
        sessao = AgentSession(
            stt=_ouvido(opcao, vad),
            llm=google.realtime.RealtimeModel(
                model="gemini-live-1", language="pt-BR", realtime_input_config=manual
            ),
            turn_handling=_turnos_locais(**sem_adiantar),
            **comum,
        )
        agente = robo.AgenteQueOuveEFala(
            instructions=instrucoes, professor=professor, ao_decidir=ao_decidir
        )
    elif opcao == "gemini":
        sessao = AgentSession(
            llm=google.realtime.RealtimeModel(model="gemini-live-1", language="pt-BR"),
            turn_handling=TurnHandlingOptions(turn_detection="realtime_llm"),
            **comum,
        )
    else:  # qwen-flash
        workspace = os.environ["DASHSCOPE_WORKSPACE_ID"]
        s = servicos.servico(opcao, "transcricao")
        sessao = AgentSession(
            # Transcrição barata em paralelo: serve à moderação e ao detector.
            stt=_ouvido(opcao, vad) if s.local else transcricao("gpt-transcribe"),
            llm=com_tutor(openai.LLM(
                model="qwen3.8-omni-flash",
                api_key=os.environ["DASHSCOPE_API_KEY"],
                base_url=f"https://{workspace}.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1",
                reasoning_effort="none",
            )),
            tts=_voz(opcao),
            # A resposta adiantada sairia antes de o áudio da pergunta estar completo.
            turn_handling=_turnos_locais(preemptive_generation={"enabled": False}),
            **comum,
        )
        agente = AgenteOmniFlash(instructions=instrucoes)

    if professor and opcao != "fish":  # no fish, quem decide o fim da fala é o fornecedor
        ajustes.append(robo.ajustar_espera(sessao, vad))
    if isinstance(sessao.stt, FalaInteira):
        sessao.stt.ao_falhar = lambda: sessao.generate_reply(
            instructions=f"Diga exatamente isto, sem acrescentar nada: {PEDIR_PARA_REPETIR}"
        ) if opcao == "gemini" else sessao.say(PEDIR_PARA_REPETIR)
    return sessao, agente
