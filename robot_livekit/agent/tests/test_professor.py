"""Regras do tutor: dicas, prova oral e moderação. Sem LiveKit, sem rede e sem modelo."""
import pytest

from tutor.moderacao import FalhaNaModeracao
from tutor.professor import (
    PEDIR_PARA_REPETIR, RECUSA, TOTAL_DE_PERGUNTAS, Analise, Professor, tema_da_prova,
)


class ModeradorFalso:
    def __init__(self, resposta=False):
        self.resposta, self.falas = resposta, []

    async def bloqueia(self, fala):
        self.falas.append(fala)
        if isinstance(self.resposta, Exception):
            raise self.resposta
        return self.resposta


class AnalistaFalso:
    """Devolve as análises na ordem. `None` imita o modelo que falhou."""

    def __init__(self, *analises):
        self.analises = list(analises)

    async def analisar(self, fala, historico, modo):
        return self.analises.pop(0) if self.analises else None


def professor(*analises, moderacao=False):
    return Professor(ModeradorFalso(moderacao), AnalistaFalso(*analises))


EXERCICIO = Analise("exercicio", tema="divisão")
ERROU = Analise("tentativa", acertou=False, tema="divisão")
ACERTOU = Analise("tentativa", acertou=True, tema="divisão")


# ---- dicas


async def test_exercicio_recebe_duas_dicas_e_so_entao_a_explicacao():
    p = professor(EXERCICIO, ERROU, ERROU)
    um = await p.turno("quanto é 84 dividido por 4?")
    dois = await p.turno("é 20?")
    tres = await p.turno("não sei")
    assert "dica 1 de 2" in um.instrucao and "não diga a resposta" in um.instrucao.lower()
    assert "dica 2 de 2" in dois.instrucao and "não diga a resposta" in dois.instrucao.lower()
    assert "explique" in tres.instrucao.lower() and "dica" not in tres.instrucao.lower()
    assert p.estado.modo == "livre"


async def test_acertar_encerra_as_dicas():
    p = professor(EXERCICIO, ACERTOU)
    await p.turno("quanto é 84 dividido por 4?")
    fim = await p.turno("é 21!")
    assert "acertou" in fim.instrucao.lower()
    assert p.estado.modo == "livre"
    assert [r.travou for r in p.perguntas()] == [False]


async def test_pergunta_simples_tem_resposta_direta():
    p = professor(Analise("pergunta", tema="espaço"))
    o = await p.turno("por que o céu é azul?")
    assert "direto" in o.instrucao and "dica" not in o.instrucao.lower()
    assert p.estado.modo == "livre"


async def test_exercicio_novo_no_meio_recomeca_as_dicas():
    p = professor(EXERCICIO, ERROU, EXERCICIO)
    await p.turno("quanto é 84 dividido por 4?")
    await p.turno("é 20?")
    o = await p.turno("agora quanto é 9 vezes 7?")
    assert "dica 1 de 2" in o.instrucao


async def test_analise_que_falha_nao_passa_de_duas_dicas():
    p = professor(None, None, None)
    await p.turno("quanto é 84 dividido por 4?")
    await p.turno("é 20?")
    o = await p.turno("é 22?")
    assert "explique" in o.instrucao.lower() and "dica" not in o.instrucao.lower()


# ---- prova oral


@pytest.mark.parametrize("fala,tema", [
    ("prova oral de frações", "frações"),
    ("Me faz uma prova oral sobre o sistema solar, por favor?", "o sistema solar"),
    ("quero fazer prova oral", ""),
    ("não quero prova oral de frações", None),
    ("o que é uma prova oral?", None),
    ("quanto é dois mais dois", None),
])
def test_reconhece_o_pedido_de_prova(fala, tema):
    assert tema_da_prova(fala) == tema


async def test_prova_faz_cinco_perguntas_comenta_cada_uma_e_resume():
    p = professor(*[Analise("resposta", acertou=True)] * 6)
    o = await p.turno("prova oral de frações")
    assert "frações" in o.instrucao and "pergunta 1 de 5" in o.instrucao
    for n in range(1, TOTAL_DE_PERGUNTAS):
        o = await p.turno(f"resposta {n}")
        assert f"resposta à pergunta {n}" in o.instrucao
        assert f"pergunta {n + 1} de 5" in o.instrucao
        assert p.estado.esperar_mais
    fim = await p.turno("resposta 5")
    assert "resposta à pergunta 5" in fim.instrucao and "resumo" in fim.instrucao
    assert "não dê nota" in fim.instrucao.lower()
    assert not p.estado.esperar_mais


async def test_prova_sem_tema_pergunta_qual_e():
    p = professor(None, Analise("conversa", tema="frações"))
    o = await p.turno("quero fazer uma prova oral")
    assert "tema" in o.dizer
    o = await p.turno("pode ser de frações")
    assert "pergunta 1 de 5" in o.instrucao and "frações" in o.instrucao


async def test_pedir_para_repetir_nao_gasta_pergunta():
    p = professor(None, None)
    await p.turno("prova oral de frações")
    o = await p.turno("não entendi, repete?")
    assert "pergunta 1" in o.instrucao and p.estado.pergunta == 1


async def test_parar_a_prova_no_meio_da_o_resumo():
    p = professor(None, Analise("resposta", acertou=False), None)
    await p.turno("prova oral de frações")
    await p.turno("um meio")
    o = await p.turno("quero parar")
    assert "resumo" in o.instrucao and p.estado.modo == "livre"


async def test_prova_nao_guarda_nota_so_onde_travou():
    p = professor(None, Analise("resposta", acertou=False), Analise("resposta", acertou=True))
    await p.turno("prova oral de frações")
    await p.turno("um meio")
    await p.turno("três quartos")
    (r,) = p.perguntas()
    assert (r.tema, r.tipo, r.travou) == ("frações", "prova", True)
    assert set(vars(r)) == {"pergunta", "tema", "tipo", "travou"}


# ---- moderação


async def test_fala_bloqueada_recebe_recusa_e_nao_muda_o_estado():
    p = professor(EXERCICIO, moderacao=False)
    await p.turno("quanto é 84 dividido por 4?")
    antes = p.estado
    p.moderador.resposta = True
    o = await p.turno("algo proibido")
    assert o.dizer == RECUSA and o.instrucao is None and o.bloqueada
    assert p.estado == antes
    assert all("proibido" not in r.pergunta for r in p.perguntas())


@pytest.mark.parametrize("erro", [FalhaNaModeracao("caiu"), RuntimeError("surpresa")])
async def test_moderacao_que_falha_pede_para_repetir(erro):
    p = professor(moderacao=erro)
    o = await p.turno("quanto é dois mais dois?")
    assert o.dizer == PEDIR_PARA_REPETIR and o.instrucao is None
    assert p.perguntas() == []


async def test_moderacao_lenta_conta_como_falha():
    import asyncio

    class Lento:
        async def bloqueia(self, fala):
            await asyncio.sleep(5)

    p = Professor(Lento(), AnalistaFalso(), limite=0.05)
    assert (await p.turno("oi")).dizer == PEDIR_PARA_REPETIR


# ---- o mesmo turno pode ser pedido duas vezes (resposta adiantada)


async def test_refazer_o_turno_nao_gasta_dica():
    p = professor(EXERCICIO, ERROU, ERROU)
    await p.turno("quanto é 84 dividido por 4?", numero=1)
    adiantada = await p.turno("é", numero=2)
    final = await p.turno("é 20?", numero=2)
    assert "dica 2 de 2" in adiantada.instrucao and "dica 2 de 2" in final.instrucao


async def test_mesma_fala_no_mesmo_turno_nao_chama_os_modelos_de_novo():
    p = professor(EXERCICIO)
    um = await p.turno("quanto é 84 dividido por 4?", numero=1)
    assert await p.turno("quanto é 84 dividido por 4?", numero=1) is um
    assert len(p.moderador.falas) == 1


async def test_cada_exercicio_aparece_uma_vez_e_marca_onde_travou():
    p = professor(EXERCICIO, ERROU, ERROU, Analise("conversa"), Analise("pergunta", tema="espaço"))
    for fala in ("quanto é 84 dividido por 4?", "20?", "não sei", "obrigado", "por que o céu é azul?"):
        await p.turno(fala)
    assert [(r.pergunta, r.tipo, r.travou) for r in p.perguntas()] == [
        ("quanto é 84 dividido por 4?", "exercicio", True),
        ("por que o céu é azul?", "pergunta", False),
    ]
