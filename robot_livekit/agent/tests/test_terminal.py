"""O modo de texto roda os dois fluxos do começo ao fim, com respostas simuladas."""
import asyncio
import subprocess
import sys

import terminal
from tutor import config


def rodar(roteiro):
    linhas = []
    asyncio.run(terminal.conversar(
        terminal.tutor_simulado(), terminal.falas_do_roteiro(roteiro), linhas.append, detalhes=True
    ))
    return "\n".join(linhas)


def test_roteiro_das_dicas():
    saida = rodar("dicas")
    ordem = ["dica 1 de 2", "dica 2 de 2", "explique a solução", "pergunta simples", "Desculpa, não posso falar",
             "Você pode repetir", "Iria para o painel"]
    posicoes = [saida.index(t) for t in ordem]
    assert posicoes == sorted(posicoes)
    assert "olhos: ouvindo" in saida and "olhos: pensando" in saida and "olhos: falando" in saida


def test_roteiro_da_prova():
    saida = rodar("prova")
    for n in range(1, 6):
        assert f"pergunta {n} de 5" in saida and f"resposta à pergunta {n}" in saida
    assert "resumo falado" in saida
    assert saida.index("resposta à pergunta 5") < saida.index("Iria para o painel")


def test_o_que_iria_para_o_painel_nao_tem_o_nome():
    saida = rodar("dicas")
    assert "Joana" in saida.split("Iria para o painel")[0]
    assert "Joana" not in saida.split("Iria para o painel")[1]


def test_comando_funciona_sem_chave():
    r = subprocess.run(
        [sys.executable, "terminal.py", "--roteiro", "prova"], cwd=config.PASTA,
        capture_output=True, text=True, encoding="utf-8", timeout=60, env={"SYSTEMROOT": "C:\\Windows", "PATH": ""},
    )
    assert r.returncode == 0, r.stderr
    assert "resumo" in r.stdout
