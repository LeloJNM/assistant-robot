from types import SimpleNamespace as N

import pytest

from tutor.moderacao import FalhaNaModeracao, ModeradorLlamaGuard, ModeradorOpenAI


class IAFalsa:
    def __init__(self, resposta):
        self.resposta = resposta

    async def completar(self, mensagens):
        if isinstance(self.resposta, Exception):
            raise self.resposta
        return self.resposta


@pytest.mark.parametrize("resposta,bloqueia", [("safe", False), ("unsafe\nS1", True), ("Unsafe S10", True)])
async def test_llama_guard(resposta, bloqueia):
    assert await ModeradorLlamaGuard(IAFalsa(resposta)).bloqueia("oi") is bloqueia


@pytest.mark.parametrize("resposta", ["", "claro, posso ajudar!", RuntimeError("fora do ar")])
async def test_llama_guard_fora_do_formato_e_falha(resposta):
    with pytest.raises(FalhaNaModeracao):
        await ModeradorLlamaGuard(IAFalsa(resposta)).bloqueia("oi")


async def test_openai():
    async def create(**_):
        return N(results=[N(flagged=True)])

    assert await ModeradorOpenAI(N(moderations=N(create=create)), "m").bloqueia("x") is True


async def test_openai_fora_do_ar_e_falha():
    async def create(**_):
        raise ConnectionError

    with pytest.raises(FalhaNaModeracao):
        await ModeradorOpenAI(N(moderations=N(create=create)), "m").bloqueia("x")
