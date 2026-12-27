"""Opções de voz, persona e modelos do agente LiveKit (item 2.8).

Trocar a opção de voz é trocar uma palavra na linha de comando (`base`, `fish`,
`gemini`, `qwen-flash`, `local`); o resto do agente não muda.
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

PASTA = Path(__file__).resolve().parent.parent
GRAVACOES = PASTA / "gravacoes"
SAIDAS = PASTA / "saidas"

# Cópia de DEFAULT_PERSONA (server/app/config.py). O servidor tem outro venv, então
# não dá para importar; um teste confere que as duas continuam iguais.
PERSONA = (
    "Você é um robô tutor de estudos amigável para uma sala maker. "
    "Responda em português do Brasil, de forma curta, clara e encorajadora, "
    "adequada para crianças e adolescentes. Evite respostas longas: fale como "
    "em uma conversa por voz."
)
# Mesma regra que o servidor acrescenta em pipeline/llm.py.
REGRA_DE_FALA = (
    "\n\nSua resposta será falada em voz alta: escreva só texto corrido, "
    "sem markdown (asteriscos, negrito, títulos, listas) e sem emojis."
)

REAIS_POR_DOLAR = 5.12  # mesma referência do server/app/config.py

# Chaves que cada opção exige no .env.
CHAVES = {
    "base": ["OPENAI_API_KEY"],
    "fish": ["OPENAI_API_KEY", "FISH_API_KEY"],
    "gemini": ["GOOGLE_API_KEY"],
    "qwen-flash": ["OPENAI_API_KEY", "DASHSCOPE_API_KEY", "DASHSCOPE_WORKSPACE_ID"],
    "local": [],
}


def carregar_env(caminho: Path = PASTA / ".env") -> None:
    """Põe as chaves do .env no ambiente. Nunca mostra nem registra os valores."""
    if not caminho.exists():
        return
    for linha in caminho.read_text(encoding="utf-8-sig").splitlines():
        nome, igual, valor = linha.strip().partition("=")
        valor = valor.strip().strip("\"'")
        if igual and valor and not nome.startswith("#"):
            os.environ.setdefault(nome.strip(), valor)


def chaves_faltando(opcao: str, ambiente: Mapping[str, str] = os.environ) -> list[str]:
    return [chave for chave in CHAVES[opcao] if not ambiente.get(chave)]


def modelo_de_transcricao() -> str:
    return os.environ.get("MODELO_TRANSCRICAO", "gpt-4o-transcribe")


def modelo_de_texto() -> str:
    return os.environ.get("MODELO_TEXTO", "gpt-4o-mini")


def modelo_de_voz() -> str:
    return os.environ.get("MODELO_VOZ", "gpt-4o-mini-tts")


VOZ = "marin"  # default_voice do servidor
