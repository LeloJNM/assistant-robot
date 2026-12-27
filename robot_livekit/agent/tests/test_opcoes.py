import pytest
from livekit.agents import inference
from livekit.agents.llm import RealtimeModel

from tutor import opcoes
from tutor.qwen_flash import AgenteOmniFlash


@pytest.fixture(autouse=True)
def chaves(monkeypatch):
    for nome in ("OPENAI_API_KEY", "FISH_API_KEY", "GOOGLE_API_KEY", "DASHSCOPE_API_KEY"):
        monkeypatch.setenv(nome, "chave-de-teste")
    monkeypatch.setenv("DASHSCOPE_WORKSPACE_ID", "ws-teste")
    for nome in ("MODELO_TRANSCRICAO", "MODELO_TEXTO", "MODELO_VOZ"):
        monkeypatch.delenv(nome, raising=False)


async def test_base_usa_os_modelos_de_hoje_e_o_detector_local():
    sessao, _ = opcoes.montar("base")
    assert sessao.stt.model == "gpt-4o-transcribe" and sessao.stt.capabilities.streaming
    assert sessao.llm.model == "gpt-4o-mini"
    assert sessao.tts.model == "gpt-4o-mini-tts"
    assert isinstance(sessao.turn_detection, inference.TurnDetector)
    assert sessao.turn_detection.model == "turn-detector-v1-mini"


async def test_a_transcricao_marca_o_texto_como_portugues():
    # É o idioma da transcrição que escolhe o limiar em português do detector.
    for modelo in ("gpt-4o-transcribe", "gpt-live-transcribe", "gpt-transcribe"):
        assert opcoes.transcricao(modelo)._opts.languages == ["pt"]


async def test_modelo_de_texto_troca_pelo_ambiente(monkeypatch):
    monkeypatch.setenv("MODELO_TEXTO", "gpt-6-luna")
    sessao, _ = opcoes.montar("base")
    assert sessao.llm.model == "gpt-6-luna"


@pytest.mark.parametrize("opcao", ["fish", "gemini"])
async def test_opcoes_que_ouvem_sozinhas_usam_o_detector_do_fornecedor(opcao):
    sessao, _ = opcoes.montar(opcao)
    assert isinstance(sessao.llm, RealtimeModel)
    assert sessao.turn_detection == "realtime_llm"


async def test_fish_fala_portugues_com_o_nosso_modelo_de_texto():
    sessao, _ = opcoes.montar("fish")
    assert sessao.llm._opts.language == "pt"
    assert sessao.llm._llm.model == "gpt-4o-mini"


async def test_qwen_flash_desliga_o_raciocinio_e_usa_singapura():
    sessao, agente = opcoes.montar("qwen-flash")
    assert isinstance(agente, AgenteOmniFlash)
    assert sessao.llm.model == "qwen3.8-omni-flash"
    assert sessao.llm._opts.reasoning_effort == "none"
    assert "ws-teste.ap-southeast-1.maas.aliyuncs.com" in str(sessao.llm._client.base_url)
    assert sessao.tts.model == "gpt-4o-mini-tts"


async def test_todas_recebem_a_mesma_persona():
    from tutor.config import PERSONA

    for opcao in ("base", "fish", "gemini", "qwen-flash"):
        _, agente = opcoes.montar(opcao)
        assert str(agente.instructions).startswith(PERSONA)
