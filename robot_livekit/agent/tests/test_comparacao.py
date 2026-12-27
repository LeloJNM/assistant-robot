"""O medidor inteiro com VAD e detector de fim de fala de verdade, sem rede."""
from falsos import TextoFalso, TranscricaoFalsa, VozFalsa
from livekit.agents import APIStatusError, Agent, AgentSession, TurnHandlingOptions, inference, llm, utils
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS

from tutor.audio import TAXA
from tutor.comparacao import Frase, medir


def sessao_falsa(segundos_de_fala):
    return AgentSession(
        stt=TranscricaoFalsa(), llm=TextoFalso(), tts=VozFalsa(segundos_de_fala),
        turn_handling=TurnHandlingOptions(
            turn_detection=inference.TurnDetector(version="v1-mini"), interruption={"mode": "vad"}
        ),
        aec_warmup_duration=None,
    )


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
