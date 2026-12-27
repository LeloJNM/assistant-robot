"""De onde vem cada etapa da conversa: da nuvem ou deste PC.

Cada etapa é um serviço no formato da OpenAI, então trocar de modelo, de fornecedor ou de
lugar é só configuração:

    ONDE_<ETAPA>    nuvem ou local (sem ela, segue a opção escolhida)
    MODELO_<ETAPA>  modelo na nuvem
    URL_<ETAPA>, CHAVE_<ETAPA>   outro fornecedor compatível na nuvem
    LOCAL_...       os mesmos nomes do server/.env para o que roda no PC
"""
from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field

from openai import AsyncOpenAI

from . import config
from .ia import IACompativel
from .moderacao import Moderador, ModeradorLlamaGuard, ModeradorOpenAI
from .professor import AnalistaIA, Professor
from .resumo import Limpador

ETAPAS = ("transcricao", "texto", "voz", "moderacao", "analise", "resumo")
_SEGUEM_O_TEXTO = ("analise", "resumo")

# Etapas que são chamadas à parte em cada opção; o resto o próprio modelo de voz faz.
_ETAPAS_DA_OPCAO = {
    "base": ETAPAS,
    "local": ETAPAS,
    "fish": ("texto", "moderacao", "analise", "resumo"),
    "gemini": ("transcricao", "moderacao", "analise", "resumo"),
    "qwen-flash": ("transcricao", "voz", "moderacao", "analise", "resumo"),
}

_NUVEM = {
    "transcricao": config.modelo_de_transcricao,
    "texto": config.modelo_de_texto,
    "voz": config.modelo_de_voz,
    "moderacao": lambda: os.environ.get("MODELO_MODERACAO", "omni-moderation-latest"),
    "analise": lambda: os.environ.get("MODELO_ANALISE") or config.modelo_de_texto(),
    "resumo": lambda: os.environ.get("MODELO_RESUMO") or config.modelo_de_texto(),
}

_OLLAMA = ("LOCAL_LLM_BASE_URL", "http://127.0.0.1:11434/v1")
_TEXTO_LOCAL = (*_OLLAMA, "LOCAL_LLM_MODEL", "gemma4:e4b")
_LOCAL = {  # variável do endereço, padrão, variável do modelo, padrão
    "transcricao": (
        "LOCAL_STT_BASE_URL", "http://127.0.0.1:8001/v1", "LOCAL_STT_MODEL", "cohere-transcribe-2.0-nano",
    ),
    "texto": _TEXTO_LOCAL,
    "voz": ("LOCAL_TTS_BASE_URL", "http://127.0.0.1:8880/v1", "LOCAL_TTS_MODEL", "kokoro"),
    "moderacao": (*_OLLAMA, "LOCAL_MODERATION_MODEL", "llama-guard3:1b"),
    "analise": _TEXTO_LOCAL,
    "resumo": _TEXTO_LOCAL,
}


@dataclass(frozen=True)
class Servico:
    local: bool
    modelo: str
    url: str | None  # None é o endereço padrão da OpenAI
    chave: str = field(repr=False)
    extra: dict = field(default_factory=dict)

    def cliente(self) -> AsyncOpenAI:
        return AsyncOpenAI(api_key=self.chave, base_url=self.url or "https://api.openai.com/v1")


def _e_local(opcao: str, etapa: str, ambiente: Mapping[str, str]) -> bool:
    variavel = f"ONDE_{etapa.upper()}"
    onde = ambiente.get(variavel)
    if not onde and etapa in _SEGUEM_O_TEXTO:
        return _e_local(opcao, "texto", ambiente)
    if onde and onde not in ("nuvem", "local"):
        raise ValueError(f"{variavel} deve ser nuvem ou local, não {onde!r}")
    return onde == "local" if onde else opcao == "local"


def servico(opcao: str, etapa: str) -> Servico:
    if _e_local(opcao, etapa, os.environ):
        url, url_padrao, modelo, modelo_padrao = _LOCAL[etapa]
        extra = {}
        if etapa in ("texto", *_SEGUEM_O_TEXTO):
            extra = json.loads(os.environ.get("LOCAL_LLM_EXTRA_BODY") or "{}")
        return Servico(
            True, os.environ.get(modelo) or modelo_padrao, os.environ.get(url) or url_padrao,
            # O cliente exige uma chave; os serviços do PC ignoram o valor.
            "local", extra,
        )
    nome = etapa.upper()
    return Servico(
        False, _NUVEM[etapa](), os.environ.get(f"URL_{nome}") or None,
        os.environ.get(f"CHAVE_{nome}") or os.environ.get("OPENAI_API_KEY", ""),
    )


def nome_da_voz(voz: Servico) -> str:
    if voz.local:
        return os.environ.get("LOCAL_TTS_VOICE") or "pf_dora"
    return os.environ.get("NOME_DA_VOZ") or config.VOZ


def chaves_faltando(opcao: str, ambiente: Mapping[str, str] = os.environ) -> list[str]:
    """Chaves que faltam para conversar com o tutor nesta opção e mistura."""
    exige = {c for c in config.CHAVES[opcao] if c != "OPENAI_API_KEY"}
    for etapa in _ETAPAS_DA_OPCAO[opcao]:
        if not _e_local(opcao, etapa, ambiente) and not ambiente.get(f"CHAVE_{etapa.upper()}"):
            exige.add("OPENAI_API_KEY")
    return sorted(c for c in exige if not ambiente.get(c))


def modelos_locais(opcao: str) -> set[str]:
    """Modelos que rodam no PC e por isso não têm custo por uso."""
    return {s.modelo for e in _ETAPAS_DA_OPCAO[opcao] if (s := servico(opcao, e)).local}


def ia(opcao: str, etapa: str) -> IACompativel:
    s = servico(opcao, etapa)
    return IACompativel(s.cliente(), s.modelo, s.extra)


def moderador(opcao: str) -> Moderador:
    s = servico(opcao, "moderacao")
    tipo = os.environ.get("TIPO_MODERACAO") or ("llama-guard" if s.local else "openai")
    if tipo == "llama-guard":
        return ModeradorLlamaGuard(ia(opcao, "moderacao"))
    if tipo == "openai":
        return ModeradorOpenAI(s.cliente(), s.modelo)
    raise ValueError(f"TIPO_MODERACAO deve ser openai ou llama-guard, não {tipo!r}")


def professor(opcao: str) -> Professor:
    return Professor(moderador(opcao), AnalistaIA(ia(opcao, "analise")))


def limpador(opcao: str) -> Limpador:
    return Limpador(ia(opcao, "resumo"))
