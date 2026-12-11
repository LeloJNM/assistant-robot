"""LLM — geração da resposta em streaming de tokens via OpenAI Chat Completions."""
from __future__ import annotations

from collections.abc import AsyncIterator

from openai import AsyncOpenAI

from ..config import settings


def build_messages(
    persona: str,
    context: str,
    history: list[dict[str, str]],
    user_text: str,
) -> list[dict[str, str]]:
    """Monta as mensagens: system (persona + contexto/RAG) + histórico + turno atual."""
    system = persona + (
        "\n\nSua resposta será falada em voz alta: escreva só texto corrido, "
        "sem markdown (asteriscos, negrito, títulos, listas) e sem emojis."
    )
    if context:
        system += (
            "\n\nUse o seguinte contexto quando for útil para responder. "
            "Se a resposta não estiver no contexto, responda com seu conhecimento geral.\n"
            f"--- CONTEXTO ---\n{context}\n--- FIM DO CONTEXTO ---"
        )
    messages = [{"role": "system", "content": system}]
    messages.extend(history)
    messages.append({"role": "user", "content": user_text})
    return messages


async def stream_reply(
    client: AsyncOpenAI,
    messages: list[dict[str, str]],
    usage_metadata: dict | None = None,
    *,
    model: str | None = None,
    extra_body: dict | None = None,
) -> AsyncIterator[str]:
    """Gera a resposta token a token.

    Se `usage_metadata` for passado, pede `stream_options.include_usage` e
    preenche os tokens do turno para o resumo de custo (cost.py). O chunk que
    carrega o usage vem por último e traz `choices` vazio — daí a leitura do
    usage acontecer antes do `continue`.

    `model`/`extra_body` (item 2.7): o engine local aponta o `client` para o
    Ollama (`/v1`) e passa o modelo local; `extra_body` leva opções fora do
    schema da OpenAI (ex.: desligar o "thinking" do Qwen3). `None` = OpenAI.
    """
    stream_args = {
        "model": model or settings.llm_model,
        "messages": messages,
        "stream": True,
    }
    if usage_metadata is not None:
        stream_args["stream_options"] = {"include_usage": True}
    if extra_body:
        stream_args["extra_body"] = extra_body

    stream = await client.chat.completions.create(**stream_args)
    async for chunk in stream:
        usage = getattr(chunk, "usage", None)
        if usage is not None and usage_metadata is not None:
            usage_metadata["prompt_tokens"] = usage.prompt_tokens
            usage_metadata["completion_tokens"] = usage.completion_tokens
        if not chunk.choices:
            continue
        delta = chunk.choices[0].delta.content
        if delta:
            yield delta
