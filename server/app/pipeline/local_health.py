"""Health check e aquecimento dos serviços do engine `local` no startup (item 2.7, T8).

Roda em background no boot, só quando algum device (ou o default global) usa o
engine `local`. Nunca derruba o servidor: um serviço fora do ar vira uma linha
clara no log, e o turno que cair nele sai como `error` + `done`, como hoje.

O aquecimento paga no boot o que a 1ª requisição pagaria: o Ollama carregar o
LLM e o Llama Guard na VRAM e o Kokoro inicializar o pipeline de voz.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

import httpx

from ..config import settings
from ..devices.store import DeviceStore
from .llm import stream_reply
from .providers import Providers
from .tts import stream_pcm16k

_TIMEOUT = 2.0  # s por ping: localhost responde em ms ou não responde


@dataclass(frozen=True)
class ServiceStatus:
    name: str
    url: str
    ok: bool
    detail: str


def _root(base_url: str) -> str:
    """`http://host:porta/v1` → `http://host:porta` (o /health fica na raiz)."""
    url = base_url.rstrip("/")
    return url[: -len("/v1")] if url.endswith("/v1") else url


async def _ping(http: httpx.AsyncClient, name: str, url: str) -> tuple[ServiceStatus, httpx.Response | None]:
    try:
        resp = await http.get(url)
    except httpx.HTTPError as e:
        return ServiceStatus(name, url, False, f"fora do ar ({type(e).__name__})"), None
    if resp.status_code != 200:
        return ServiceStatus(name, url, False, f"respondeu HTTP {resp.status_code}"), resp
    return ServiceStatus(name, url, True, "ok"), resp


async def check_local_services(http: httpx.AsyncClient) -> list[ServiceStatus]:
    """Pinga STT, LLM (Ollama) e TTS. No Ollama, confere também se o modelo do
    LLM e o da moderação estão baixados (o erro mais provável na 1ª subida)."""
    stt, _ = await _ping(http, "STT", f"{_root(settings.local_stt_base_url)}/health")

    llm, resp = await _ping(http, "LLM", f"{settings.local_llm_base_url.rstrip('/')}/models")
    if llm.ok and resp is not None:
        try:
            have = {m.get("id") for m in resp.json().get("data", [])}
        except ValueError:
            have = set()
        wanted = [settings.local_llm_model, settings.local_moderation_model]
        missing = [m for m in wanted if m and m not in have]
        if missing:
            pulls = "; ".join(f"ollama pull {m}" for m in missing)
            llm = ServiceStatus(llm.name, llm.url, False, f"modelo não baixado: {pulls}")

    tts, _ = await _ping(http, "TTS", f"{_root(settings.local_tts_base_url)}/health")
    return [stt, llm, tts]


async def warm_up(providers: Providers, *, llm: bool = True, tts: bool = True) -> None:
    """1 token do LLM e 1 frase curta no TTS, pelo mesmo caminho do turno."""
    if llm:
        gen = stream_reply(
            providers.llm_client,
            [{"role": "user", "content": "Diga oi."}],
            model=providers.llm_model,
            extra_body=providers.llm_extra_body,
        )
        try:
            async for _ in gen:
                break  # 1 token basta: o modelo já está na VRAM
        finally:
            await gen.aclose()
    if tts:
        voice = providers.resolve_voice(settings.local_tts_voice)
        async for _ in stream_pcm16k(
            providers.tts_client, "Olá.", voice, model=providers.tts_model, src_rate=providers.tts_rate
        ):
            pass


async def local_startup(engine, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
    """Health check + aquecimento. Loga tudo com o prefixo `[LOCAL]` e nunca levanta."""
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT, transport=transport) as http:
            status = await check_local_services(http)
    except Exception as e:  # noqa: BLE001 — o boot não pode cair por causa disso
        print(f"[LOCAL] health check falhou: {e!r}")
        return
    for s in status:
        mark = "ok" if s.ok else "PROBLEMA"
        print(f"[LOCAL] {s.name} {mark}: {s.detail} ({s.url})")
    by_name = {s.name: s.ok for s in status}
    if not all(by_name.values()):
        print("[LOCAL] engine local com serviço fora do ar: turnos nele vão falhar. "
              "Ver docs/local-models-setup.md")

    for stage, kw in (("LLM", {"llm": True, "tts": False}), ("TTS", {"llm": False, "tts": True})):
        if not by_name.get(stage):
            continue
        t0 = time.monotonic()
        try:
            await warm_up(engine.providers, **kw)
        except Exception as e:  # noqa: BLE001
            print(f"[LOCAL] aquecimento do {stage} falhou: {e!r}")
        else:
            print(f"[LOCAL] {stage} aquecido em {time.monotonic() - t0:.1f} s")
        if stage == "LLM":
            # O Llama Guard mora no mesmo Ollama. Sem aquecer, o 1º turno pagava
            # ~5 s carregando ele. `check` já é fail-open (não levanta).
            t0 = time.monotonic()
            await engine.moderation.check("Oi.", "standard")
            print(f"[LOCAL] moderação aquecida em {time.monotonic() - t0:.1f} s")


async def local_engine_in_use(store: DeviceStore) -> bool:
    """O engine `local` é o default global ou a escolha de algum device."""
    if settings.voice_engine == "local":
        return True
    return any(d.config.voice_engine == "local" for d in await store.list_devices())
