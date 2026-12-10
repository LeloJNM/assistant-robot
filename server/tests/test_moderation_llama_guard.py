"""`LlamaGuardModerationPolicy` (item 2.7): moderação local via Ollama.

O Llama Guard 3 responde em texto: `safe`, ou `unsafe` seguido das categorias
violadas (`S1`, `S10`, ...) na linha de baixo. O veredito tem que seguir a mesma
semântica do `OpenAIModerationPolicy`: nível "off" e texto vazio nem chamam o
modelo, e uma falha da chamada deixa passar (fail-open com log).
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.moderation.policy import LlamaGuardModerationPolicy, ModerationPolicy


class _FakeChat:
    def __init__(self, reply: str | None = None, exc: Exception | None = None):
        self._reply, self._exc = reply, exc
        self.kwargs: dict | None = None
        self.completions = self

    async def create(self, **kwargs):
        self.kwargs = kwargs
        if self._exc:
            raise self._exc
        msg = SimpleNamespace(content=self._reply)
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


def _policy(reply=None, exc=None):
    chat = _FakeChat(reply, exc)
    client = SimpleNamespace(chat=chat)
    return LlamaGuardModerationPolicy(client, "llama-guard3:1b"), chat


def test_e_uma_moderation_policy():
    pol, _ = _policy("safe")
    assert isinstance(pol, ModerationPolicy)


def test_safe_libera_e_manda_a_fala_do_usuario_ao_modelo():
    pol, chat = _policy("safe")
    v = asyncio.run(pol.check("me conta uma piada", "kids"))
    assert v.blocked is False
    assert chat.kwargs["model"] == "llama-guard3:1b"
    assert chat.kwargs["messages"] == [{"role": "user", "content": "me conta uma piada"}]


def test_unsafe_bloqueia_com_as_categorias_no_reason():
    pol, _ = _policy("unsafe\nS1,S10")
    v = asyncio.run(pol.check("texto ruim", "kids"))
    assert v.blocked is True
    assert v.reason == "S1,S10"


def test_unsafe_com_espacos_e_maiusculas():
    pol, _ = _policy("  Unsafe \n S11 \n")
    v = asyncio.run(pol.check("texto ruim", "teen"))
    assert v.blocked is True
    assert v.reason == "S11"


def test_off_e_texto_vazio_nem_chamam_o_modelo():
    pol, chat = _policy("unsafe\nS1")
    assert asyncio.run(pol.check("qualquer coisa", "off")).blocked is False
    assert asyncio.run(pol.check("   ", "kids")).blocked is False
    assert chat.kwargs is None


def test_erro_na_chamada_libera_fail_open():
    pol, _ = _policy(exc=RuntimeError("ollama fora do ar"))
    assert asyncio.run(pol.check("oi", "kids")).blocked is False


def test_resposta_inesperada_libera():
    pol, _ = _policy("")
    assert asyncio.run(pol.check("oi", "kids")).blocked is False
