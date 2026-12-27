import numpy as np
from livekit.agents.metrics.usage import LLMModelUsage

from tutor.relatorio import guardar, tabela


def test_tabela_mostra_a_medicao_guardada(tmp_path):
    bruto = {
        "frases": [
            {"id": "01", "pausa": False, "acertou": True, "motivo": "ok", "espera": 1.25},
            {"id": "11", "pausa": True, "acertou": False, "motivo": "cortou", "espera": 2.25},
        ],
        "interrupcoes": [0.5, None], "dialogo": [], "erro": None, "segundos": 60.0,
        "usos": [LLMModelUsage(provider="o", model="gpt-4o-mini", output_tokens=100_000)],
        "conversa": np.full(100, 500, np.int16),
    }
    arquivo = guardar("base", "gravadas", bruto, tmp_path)
    assert arquivo.with_suffix(".wav").exists()
    texto = tabela(tmp_path)
    assert "| base | gravadas | R$ 0,307 | 1,8 s | 1 de 2 | 1 de 2, 0,5 s | - |  |" in texto


def test_tabela_do_microfone_mostra_nota_e_cortes(tmp_path):
    bruto = {"esperas": [1.0, 3.0], "cortes": 1, "interrupcoes": [], "nota": 4,
             "segundos": 60.0, "usos": [], "dialogo": [], "erro": None}
    guardar("fish", "microfone", bruto, tmp_path)
    assert "1 cortes em 3 respostas | 0 de 0 | 4 |" in tabela(tmp_path)
