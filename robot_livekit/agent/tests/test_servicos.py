"""De onde vem cada etapa: nuvem, PC ou uma mistura. Só configuração, sem rede."""
import pytest

from tutor import config, servicos


@pytest.fixture(autouse=True)
def ambiente_limpo(monkeypatch):
    import os

    for nome in list(os.environ):
        if nome.startswith(("ONDE_", "MODELO_", "URL_", "CHAVE_", "LOCAL_", "TIPO_")) or nome.endswith("_API_KEY"):
            monkeypatch.delenv(nome)


def test_opcao_local_usa_os_mesmos_servicos_do_servidor():
    # Os padrões são os de server/app/config.py; o teste lê o arquivo para não divergirem.
    import re
    from pathlib import Path

    fonte = (Path(__file__).parents[3] / "server/app/config.py").read_text(encoding="utf-8")
    padrao = lambda nome: re.search(rf'^    {nome}: \w+ = "?([^"\s]+)"?', fonte, re.M)[1]  # noqa: E731
    s = {e: servicos.servico("local", e) for e in servicos.ETAPAS}
    assert (s["transcricao"].url, s["transcricao"].modelo) == (
        padrao("local_stt_base_url"), padrao("local_stt_model"))
    assert (s["texto"].url, s["texto"].modelo) == (padrao("local_llm_base_url"), padrao("local_llm_model"))
    assert (s["voz"].url, s["voz"].modelo) == (padrao("local_tts_base_url"), padrao("local_tts_model"))
    assert servicos.nome_da_voz(s["voz"]) == padrao("local_tts_voice")
    assert (s["moderacao"].url, s["moderacao"].modelo) == (
        padrao("local_llm_base_url"), padrao("local_moderation_model"))
    assert s["resumo"] == s["analise"] == s["texto"]
    assert all(x.local for x in s.values())


def test_local_nao_exige_chave():
    assert config.chaves_faltando("local", {}) == []
    assert servicos.chaves_faltando("local", {}) == []


def test_endereco_modelo_e_voz_locais_vem_do_ambiente(monkeypatch):
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://127.0.0.1:9999/v1")
    monkeypatch.setenv("LOCAL_LLM_MODEL", "qwen3.5:4b")
    monkeypatch.setenv("LOCAL_LLM_EXTRA_BODY", '{"reasoning_effort":"none"}')
    monkeypatch.setenv("LOCAL_TTS_VOICE", "pm_alex")
    texto = servicos.servico("local", "texto")
    assert (texto.url, texto.modelo, texto.extra) == (
        "http://127.0.0.1:9999/v1", "qwen3.5:4b", {"reasoning_effort": "none"})
    assert servicos.nome_da_voz(servicos.servico("local", "voz")) == "pm_alex"


def test_mistura_texto_na_nuvem_com_voz_local(monkeypatch):
    monkeypatch.setenv("ONDE_VOZ", "local")
    assert servicos.servico("base", "voz").local
    assert not servicos.servico("base", "texto").local
    monkeypatch.delenv("ONDE_VOZ")
    monkeypatch.setenv("ONDE_TEXTO", "nuvem")
    assert servicos.chaves_faltando("local", {"ONDE_TEXTO": "nuvem"}) == ["OPENAI_API_KEY"]


def test_analise_e_resumo_acompanham_o_texto_se_ninguem_disser_outra_coisa(monkeypatch):
    monkeypatch.setenv("ONDE_TEXTO", "local")
    assert servicos.servico("base", "resumo").local
    monkeypatch.setenv("ONDE_RESUMO", "nuvem")
    assert not servicos.servico("base", "resumo").local


def test_trocar_de_fornecedor_na_nuvem_e_so_configuracao(monkeypatch):
    monkeypatch.setenv("URL_VOZ", "https://voz.exemplo/v1")
    monkeypatch.setenv("MODELO_VOZ", "outra-voz")
    monkeypatch.setenv("CHAVE_VOZ", "k")
    s = servicos.servico("base", "voz")
    assert (s.url, s.modelo, s.chave) == ("https://voz.exemplo/v1", "outra-voz", "k")


def test_onde_desconhecido_e_erro(monkeypatch):
    monkeypatch.setenv("ONDE_VOZ", "marte")
    with pytest.raises(ValueError, match="ONDE_VOZ"):
        servicos.servico("base", "voz")


@pytest.mark.parametrize("opcao,faltam", [
    ("base", ["OPENAI_API_KEY"]),
    ("fish", ["FISH_API_KEY", "OPENAI_API_KEY"]),
    ("gemini", ["GOOGLE_API_KEY", "OPENAI_API_KEY"]),  # moderação e análise
    ("qwen-flash", ["DASHSCOPE_API_KEY", "DASHSCOPE_WORKSPACE_ID", "OPENAI_API_KEY"]),
])
def test_chaves_que_o_tutor_precisa(opcao, faltam):
    assert servicos.chaves_faltando(opcao, {}) == faltam


def test_tudo_local_menos_quem_fala_dispensa_a_openai():
    ambiente = {f"ONDE_{e.upper()}": "local" for e in servicos.ETAPAS} | {"FISH_API_KEY": "x"}
    assert servicos.chaves_faltando("fish", ambiente) == []


def test_moderacao_escolhe_o_formato_pelo_lugar(monkeypatch):
    from tutor.moderacao import ModeradorLlamaGuard, ModeradorOpenAI

    assert isinstance(servicos.moderador("local"), ModeradorLlamaGuard)
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    assert isinstance(servicos.moderador("base"), ModeradorOpenAI)
    monkeypatch.setenv("TIPO_MODERACAO", "llama-guard")
    assert isinstance(servicos.moderador("base"), ModeradorLlamaGuard)
