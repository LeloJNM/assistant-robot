import ast
from pathlib import Path

import pytest

from tutor import config

RAIZ = Path(__file__).resolve().parents[3]


def _constante_do_servidor(nome: str):
    arvore = ast.parse((RAIZ / "server/app/config.py").read_text(encoding="utf-8"))
    for no in arvore.body:
        if isinstance(no, ast.Assign) and no.targets[0].id == nome:
            return ast.literal_eval(no.value)
    raise AssertionError(f"{nome} não existe mais em server/app/config.py")


def test_persona_e_a_mesma_do_servidor():
    assert config.PERSONA == _constante_do_servidor("DEFAULT_PERSONA")


def test_env_preenche_o_ambiente_sem_sobrescrever(tmp_path, monkeypatch):
    monkeypatch.setenv("JA_EXISTE", "ambiente")
    monkeypatch.delenv("NOVA", raising=False)
    monkeypatch.delenv("VAZIA", raising=False)
    env = tmp_path / ".env"
    env.write_text('# comentário\nNOVA="valor"\nJA_EXISTE=arquivo\nVAZIA=\n', encoding="utf-8")
    config.carregar_env(env)
    import os

    assert os.environ["NOVA"] == "valor"
    assert os.environ["JA_EXISTE"] == "ambiente"
    assert "VAZIA" not in os.environ


def test_env_salvo_com_bom_pelo_bloco_de_notas(tmp_path, monkeypatch):
    monkeypatch.delenv("PRIMEIRA", raising=False)
    env = tmp_path / ".env"
    env.write_text("PRIMEIRA=1\n", encoding="utf-8-sig")
    config.carregar_env(env)
    import os

    assert os.environ["PRIMEIRA"] == "1"


@pytest.mark.parametrize(
    "opcao,chaves,faltam",
    [
        ("base", {"OPENAI_API_KEY"}, []),
        ("fish", {"OPENAI_API_KEY"}, ["FISH_API_KEY"]),
        ("gemini", set(), ["GOOGLE_API_KEY"]),
        ("qwen-flash", {"OPENAI_API_KEY"}, ["DASHSCOPE_API_KEY", "DASHSCOPE_WORKSPACE_ID"]),
    ],
)
def test_chaves_que_faltam_por_opcao(opcao, chaves, faltam):
    assert config.chaves_faltando(opcao, {c: "x" for c in chaves}) == faltam
