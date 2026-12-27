import pytest
from livekit.agents.metrics.usage import LLMModelUsage, STTModelUsage, TTSModelUsage

from tutor.custos import calcular


def test_base_soma_transcricao_texto_e_voz():
    r = calcular(
        [
            LLMModelUsage(provider="openai", model="gpt-4o-mini", input_tokens=1_000_000,
                          input_cached_tokens=400_000, output_tokens=1_000_000),
            TTSModelUsage(provider="openai", model="gpt-4o-mini-tts", input_tokens=1_000_000,
                          output_tokens=1_000_000),
            STTModelUsage(provider="openai", model="gpt-4o-transcribe", input_tokens=1_000_000,
                          output_tokens=1_000_000),
        ],
        segundos=60,
    )
    # texto: 600k a 0,15 + 400k em cache a 0,075 + 0,60 de saída
    assert r["itens"]["gpt-4o-mini"] == pytest.approx(0.09 + 0.03 + 0.60)
    assert r["itens"]["gpt-4o-mini-tts"] == pytest.approx(12.60)
    assert r["itens"]["gpt-4o-transcribe"] == pytest.approx(16.00)
    assert r["usd"] == pytest.approx(0.72 + 12.60 + 16.00)
    assert r["brl_por_min"] == pytest.approx(r["usd"] * 5.12)
    assert r["avisos"] == []


def test_transcricao_ao_vivo_cobra_o_tempo_todo_de_sessao():
    # Todo o áudio vai para o modelo, inclusive o silêncio, e a cobrança é por minuto.
    uso = STTModelUsage(provider="openai", model="gpt-live-transcribe")
    assert calcular([uso], segundos=120)["usd"] == pytest.approx(0.034)


def test_transcricao_por_trecho_cobra_so_o_que_foi_enviado():
    uso = STTModelUsage(provider="openai", model="gpt-transcribe", audio_duration=30)
    assert calcular([uso], segundos=600)["usd"] == pytest.approx(0.00225)


def test_voz_sem_tokens_vira_estimativa_avisada():
    uso = TTSModelUsage(provider="openai", model="gpt-4o-mini-tts", audio_duration=60)
    r = calcular([uso], segundos=60)
    assert r["usd"] == pytest.approx(0.015)
    assert any("estimativa" in a for a in r["avisos"])


def test_modelo_sem_preco_nao_pega_emprestado_o_de_outro():
    uso = LLMModelUsage(provider="x", model="inventado", input_tokens=10)
    r = calcular([uso], segundos=60)
    assert r["usd"] is None and r["brl_por_min"] is None
    assert any("inventado" in a for a in r["avisos"])


def test_fish_soma_a_hora_de_sessao_arredondada_para_cima():
    r = calcular([], segundos=59.2, opcao="fish")
    assert r["itens"]["fish live-3"] == pytest.approx(60 / 3600)


def test_gemini_separa_audio_texto_e_cache():
    uso = LLMModelUsage(
        provider="google", model="gemini-live-1",
        input_tokens=3_000_000, input_audio_tokens=2_000_000, input_text_tokens=1_000_000,
        input_cached_tokens=1_000_000, input_cached_audio_tokens=1_000_000,
        output_tokens=2_000_000, output_audio_tokens=1_000_000, output_text_tokens=1_000_000,
    )
    # áudio 1M a 3 + 1M em cache a 0,15; texto 0,75; saída 12 + 4,50
    assert calcular([uso], segundos=60)["usd"] == pytest.approx(3 + 0.15 + 0.75 + 12 + 4.5)


def test_tokens_sem_modalidade_sao_cobrados_pelo_preco_mais_caro():
    uso = LLMModelUsage(provider="google", model="gemini-live-1", output_tokens=1_000_000)
    r = calcular([uso], segundos=60)
    assert r["usd"] == pytest.approx(12)
    assert any("modalidade" in a for a in r["avisos"])


def test_modelo_que_roda_no_pc_nao_tem_custo():
    uso = LLMModelUsage(provider="x", model="gemma4:e4b", input_tokens=1000, output_tokens=1000)
    r = calcular([uso], 60, "local", {"gemma4:e4b"})
    assert (r["usd"], r["avisos"]) == (0.0, [])
