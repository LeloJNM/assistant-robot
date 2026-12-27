"""O professor dentro de sessões do LiveKit, com modelos de mentira."""
import asyncio

import numpy as np
import pytest
from falsos import TextoFalso, TranscricaoFalsa, VozFalsa
from livekit import rtc
from livekit.agents import AgentSession, Agent, TurnHandlingOptions, inference, llm, utils
from livekit.agents.types import NOT_GIVEN

from tutor import opcoes, robo
from tutor.audio import TAXA, EntradaDeArquivo, SaidaMedida
from tutor.professor import PEDIR_PARA_REPETIR, RECUSA, Analise, Professor


class ModeradorFalso:
    def __init__(self):
        self.proibidas, self.caiu, self.falas = set(), False, []

    async def bloqueia(self, fala):
        self.falas.append(fala)
        if self.caiu:
            raise RuntimeError
        return fala in self.proibidas


class AnalistaFalso:
    def __init__(self, *analises):
        self.analises = list(analises)

    async def analisar(self, *_):
        return self.analises.pop(0) if self.analises else Analise("conversa")


class TextoGravador(TextoFalso):
    def __init__(self):
        super().__init__()
        self.pedidos = []

    def chat(self, *, chat_ctx, **k):
        self.pedidos.append([(m.role, m.text_content) for m in chat_ctx.items if m.type == "message"])
        return super().chat(chat_ctx=chat_ctx, **k)


@pytest.fixture
async def conversa():
    """Sessão só de texto: devolve uma função que manda uma fala e espera a resposta."""
    moderador, modelo = ModeradorFalso(), TextoGravador()
    analista = AnalistaFalso()
    tutor = robo.TextoDoTutor(modelo, Professor(moderador, analista), lambda o: None)
    async with utils.http_context.open(), AgentSession(llm=tutor) as sessao:
        await sessao.start(Agent(instructions="persona"), record=False)

        async def dizer(fala):
            await sessao.generate_reply(user_input=fala)
            return sessao.history.items[-1].text_content

        dizer.moderador, dizer.modelo, dizer.analista = moderador, modelo, analista
        yield dizer


async def test_a_orientacao_vai_na_mensagem_de_sistema_e_nao_na_fala(conversa):
    conversa.analista.analises = [Analise("exercicio", tema="divisão")]
    assert await conversa("quanto é 84 dividido por 4?") == "Resposta."
    (pedido,) = conversa.modelo.pedidos
    assert pedido[0][0] == "system" and "persona" in pedido[0][1] and "dica 1 de 2" in pedido[0][1]
    assert pedido[1:] == [("user", "quanto é 84 dividido por 4?")]


async def test_fala_bloqueada_nao_chega_ao_modelo_nem_depois(conversa):
    conversa.moderador.proibidas = {"algo proibido"}
    assert await conversa("algo proibido") == RECUSA
    assert conversa.modelo.pedidos == []
    await conversa("oi")
    assert all("proibido" not in texto for _, texto in conversa.modelo.pedidos[0])


async def test_moderacao_fora_do_ar_pede_para_repetir(conversa):
    conversa.moderador.caiu = True
    assert await conversa("oi") == PEDIR_PARA_REPETIR
    assert conversa.modelo.pedidos == []


async def test_prova_espera_mais_e_depois_volta_ao_normal():
    sessao = AgentSession(llm=TextoFalso())
    detector = inference.VAD(model="silero")
    ajustar = robo.ajustar_espera(sessao, detector)
    p = Professor(ModeradorFalso(), AnalistaFalso())
    ajustar(await p.turno("prova oral de frações"))
    assert sessao.options.endpointing["max_delay"] == robo.ESPERA_NA_PROVA["max_delay"]
    assert detector._opts.min_silence_duration == robo.PAUSA_NA_PROVA
    ajustar(await p.turno("quero parar"))
    assert sessao.options.endpointing["max_delay"] == robo.ESPERA_NORMAL["max_delay"]
    assert detector._opts.min_silence_duration == robo.PAUSA_NORMAL


# ---- modelo único, que ouve e fala


class SessaoUnica(llm.RealtimeSession):
    def __init__(self, modelo):
        super().__init__(modelo)
        self.pedidos, self._ctx = [], llm.ChatContext.empty()

    chat_ctx = property(lambda self: self._ctx)
    tools = property(lambda self: llm.ToolContext.empty())

    async def update_instructions(self, instructions): ...
    async def update_chat_ctx(self, chat_ctx): self._ctx = chat_ctx
    async def update_tools(self, tools): ...
    def update_options(self, *, tool_choice=NOT_GIVEN): ...
    def push_audio(self, frame): ...
    def push_video(self, frame): ...
    def commit_audio(self): ...
    def clear_audio(self): ...
    def interrupt(self): ...
    def truncate(self, **_): ...
    async def aclose(self): ...

    def generate_reply(self, *, instructions=NOT_GIVEN, tool_choice=NOT_GIVEN, tools=NOT_GIVEN):
        self.pedidos.append(instructions)

        async def um(valor):
            yield valor

        async def nada():
            return
            yield

        modalidades = asyncio.get_running_loop().create_future()
        modalidades.set_result(["audio", "text"])
        som = rtc.AudioFrame(np.full(TAXA // 2, 900, np.int16).tobytes(), TAXA, 1, TAXA // 2)
        evento = llm.GenerationCreatedEvent(
            message_stream=um(llm.MessageGeneration("m1", um("Resposta."), um(som), modalidades)),
            function_stream=nada(), user_initiated=True,
        )
        pronto = asyncio.get_running_loop().create_future()
        asyncio.get_running_loop().call_soon(lambda: (self.emit("generation_created", evento), pronto.set_result(evento)))
        return pronto


class ModeloUnico(llm.RealtimeModel):
    def __init__(self):
        super().__init__(capabilities=llm.RealtimeCapabilities(
            message_truncation=False, turn_detection=False, user_transcription=False,
            auto_tool_reply_generation=False, audio_output=True, manual_function_calls=False,
        ))
        self.sessao = None

    def session(self, **_):
        self.sessao = SessaoUnica(self)
        return self.sessao

    async def aclose(self): ...


async def ouvir(sessao, agente, pergunta, ate):
    entrada, saida = EntradaDeArquivo(), SaidaMedida()
    sessao.input.audio, sessao.output.audio = entrada, saida
    olhos = []
    robo.acompanhar_olhos(sessao, olhos.append)
    async with utils.http_context.open():
        await sessao.start(agente, record=False)
        await asyncio.sleep(0.5)
        await entrada.tocar(pergunta)
        async with asyncio.timeout(20):
            while not ate(saida, olhos):
                await asyncio.sleep(0.05)
        await sessao.aclose()
    return olhos


TURNOS = TurnHandlingOptions(
    turn_detection=inference.TurnDetector(version="v1-mini"), interruption={"mode": "vad"},
    preemptive_generation={"enabled": False},
)


@pytest.mark.parametrize("bloqueia", [False, True])
async def test_modelo_unico_so_responde_depois_da_orientacao(pergunta, bloqueia):
    moderador, modelo = ModeradorFalso(), ModeloUnico()
    if bloqueia:
        moderador.proibidas = {"what is seven times eight?"}
    p = Professor(moderador, AnalistaFalso(Analise("exercicio", tema="multiplicação")))
    sessao = AgentSession(stt=TranscricaoFalsa(), llm=modelo, turn_handling=TURNOS)
    agente = robo.AgenteQueOuveEFala(instructions="x", professor=p, ao_decidir=lambda o: None)
    await ouvir(sessao, agente, pergunta, lambda saida, olhos: saida.segmentos and olhos[-1] == "ouvindo")
    (pedido,) = modelo.sessao.pedidos
    assert (RECUSA in pedido) if bloqueia else ("dica 1 de 2" in pedido)


async def test_olhos_mostram_ouvindo_pensando_e_falando(pergunta):
    tutor = robo.TextoDoTutor(TextoFalso(), Professor(ModeradorFalso(), AnalistaFalso()), lambda o: None)
    sessao = AgentSession(stt=TranscricaoFalsa(), llm=tutor, tts=VozFalsa(0.5), turn_handling=TURNOS)
    olhos = await ouvir(
        sessao, Agent(instructions="x"), pergunta,
        lambda saida, olhos: "falando" in olhos and olhos[-1] == "ouvindo",
    )
    assert olhos == ["ouvindo", "pensando", "falando", "ouvindo"]


# ---- montagem


@pytest.fixture
def chaves(monkeypatch):
    for nome in ("OPENAI_API_KEY", "FISH_API_KEY", "GOOGLE_API_KEY", "DASHSCOPE_API_KEY", "DASHSCOPE_WORKSPACE_ID"):
        monkeypatch.setenv(nome, "teste")


@pytest.mark.parametrize("opcao", ["base", "fish", "gemini", "qwen-flash", "local"])
async def test_toda_opcao_passa_pelo_professor_e_deixa_interromper(chaves, opcao):
    sessao, agente = opcoes.montar(opcao, professor=Professor(ModeradorFalso(), AnalistaFalso()))
    if opcao == "gemini":
        assert isinstance(agente, robo.AgenteQueOuveEFala)
        assert not sessao.llm.capabilities.turn_detection
    else:
        modelo = sessao.llm._llm if opcao == "fish" else sessao.llm
        assert isinstance(modelo, robo.TextoDoTutor)
    assert sessao.options.interruption["enabled"]
    assert sessao.options.user_away_timeout == 60


async def test_silencio_encerra_a_conversa(monkeypatch):
    sessao = AgentSession(llm=TextoFalso(), user_away_timeout=0.2)
    fim = asyncio.Event()
    robo.encerrar_no_silencio(sessao, fim.set)
    async with utils.http_context.open(), sessao:
        await sessao.start(Agent(instructions="x"), record=False)
        await asyncio.wait_for(fim.wait(), 3)


async def test_olhos_chegam_na_ordem_mesmo_se_um_envio_falhar():
    sessao = AgentSession(llm=TextoFalso())
    recebidos = []

    async def publicar(estado):
        if estado == "pensando":
            raise ConnectionError
        recebidos.append(estado)

    tarefa = robo.mostrar_olhos(sessao, publicar)
    for estado in ("listening", "thinking", "speaking", "listening"):
        sessao._update_agent_state(estado)
    await asyncio.sleep(0.05)
    tarefa.cancel()
    assert recebidos == ["ouvindo", "falando", "ouvindo"]
