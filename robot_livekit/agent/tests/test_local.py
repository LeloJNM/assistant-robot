"""A opção local conversa, modera e resume sem sair do PC e sem nenhuma chave.

Os quatro serviços são HTTP de verdade em 127.0.0.1, com respostas prontas. Qualquer busca
de nome ou conexão para fora vira erro e aparece na lista.
"""
import asyncio
import ipaddress
import json
import os
import socket

import numpy as np
import pytest
from aiohttp import web
from livekit.agents import utils

from tutor import opcoes, resumo, robo, servicos
from tutor.audio import TAXA, EntradaDeArquivo, SaidaMedida


@pytest.fixture
async def so_este_pc(monkeypatch):
    tentativas = []

    def conferir(host):
        host = host.decode() if isinstance(host, bytes) else host
        try:
            dentro = host in (None, "", "localhost") or ipaddress.ip_address(host).is_loopback
        except ValueError:
            dentro = False
        if not dentro:
            tentativas.append(host)
            raise OSError(f"conexão para fora do PC: {host}")

    buscar, conectar = socket.getaddrinfo, socket.socket.connect
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: (conferir(host), buscar(host, *a, **k))[1])
    monkeypatch.setattr(socket.socket, "connect", lambda s, destino: (conferir(destino[0]), conectar(s, destino))[1])
    laco = asyncio.get_running_loop()
    original = laco.sock_connect  # o asyncio do Windows não passa por socket.connect

    async def sock_connect(sock, destino):
        conferir(destino[0])
        return await original(sock, destino)

    monkeypatch.setattr(laco, "sock_connect", sock_connect)
    return tentativas


@pytest.fixture
async def pc(monkeypatch):
    for nome in list(os.environ):
        if nome.endswith(("_API_KEY", "_API_SECRET")) or nome.startswith(("ONDE_", "URL_", "CHAVE_", "MODELO_", "LIVEKIT_")):
            monkeypatch.delenv(nome)
    pedidos = []

    async def transcrever(req):
        campos = {}
        async for parte in await req.multipart():
            campos[parte.name] = await parte.read()
        pedidos.append(("stt", campos["model"].decode(), len(campos["file"])))
        return web.json_response({"text": "quanto é sete vezes oito?"})

    async def conversar(req):
        corpo = await req.json()
        sistema = str(corpo["messages"][0]["content"])
        pedidos.append(("chat", corpo["model"], sistema))
        if corpo["model"] == "llama-guard3:1b":
            texto = "safe"
        elif "classifica" in sistema:
            texto = '```json\n{"tipo": "exercicio", "acertou": null, "tema": "multiplicação"}\n```'
        elif "painel" in sistema:
            texto = json.dumps([{"i": 0, "pergunta": "Quanto é 7 vezes 8?", "tema": "multiplicação"}])
        else:
            texto = "Pense em sete vezes quatro e dobre."
        if not corpo.get("stream"):
            return web.json_response({
                "id": "1", "object": "chat.completion", "created": 0, "model": corpo["model"],
                "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": texto}}],
            })
        r = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await r.prepare(req)
        pedaco = {
            "id": "1", "object": "chat.completion.chunk", "created": 0, "model": corpo["model"],
            "choices": [{"index": 0, "delta": {"role": "assistant", "content": texto}, "finish_reason": None}],
        }
        await r.write(f"data: {json.dumps(pedaco)}\n\ndata: [DONE]\n\n".encode())
        return r

    async def falar(req):
        corpo = await req.json()
        pedidos.append(("tts", corpo["model"], corpo["voice"]))
        som = np.full(TAXA // 2, 900, np.int16).tobytes()
        return web.Response(body=som, content_type="audio/pcm")

    app = web.Application()
    app.router.add_post("/v1/audio/transcriptions", transcrever)
    app.router.add_post("/v1/chat/completions", conversar)
    app.router.add_post("/v1/audio/speech", falar)
    executor = web.AppRunner(app)
    await executor.setup()
    porta = web.TCPSite(executor, "127.0.0.1", 0)
    await porta.start()
    url = f"http://127.0.0.1:{porta._server.sockets[0].getsockname()[1]}/v1"
    for nome in ("LOCAL_STT_BASE_URL", "LOCAL_LLM_BASE_URL", "LOCAL_TTS_BASE_URL"):
        monkeypatch.setenv(nome, url)
    yield pedidos
    await executor.cleanup()


async def conversar_uma_vez(opcao, pergunta):
    professor = servicos.professor(opcao)
    sessao, agente = opcoes.montar(opcao, professor=professor)
    entrada, saida = EntradaDeArquivo(), SaidaMedida()
    sessao.input.audio, sessao.output.audio = entrada, saida
    olhos, erros = [], []
    robo.acompanhar_olhos(sessao, olhos.append)
    sessao.on("error", lambda ev: erros.append(ev.error))
    async with utils.http_context.open():
        await sessao.start(agente, record=False)
        await asyncio.sleep(0.5)
        await entrada.tocar(pergunta)
        async with asyncio.timeout(30):
            while not (saida.segmentos and olhos[-1] == "ouvindo"):
                await asyncio.sleep(0.05)
        await sessao.aclose()
    assert erros == []
    return professor, sessao


async def test_a_conversa_local_nao_sai_do_pc_nem_pede_chave(so_este_pc, pc, pergunta):
    professor, sessao = await conversar_uma_vez("local", pergunta)
    limpas = await servicos.limpador("local").limpar(professor.perguntas())

    assert so_este_pc == []
    assert [m.text_content for m in sessao.history.items if m.type == "message"] == [
        "quanto é sete vezes oito?", "Pense em sete vezes quatro e dobre."]
    assert limpas == [{"pergunta": "Quanto é 7 vezes 8?", "tema": "multiplicação", "tipo": "exercicio", "travou": False}]
    usados = {(etapa, modelo) for etapa, modelo, _ in pc}
    assert usados == {
        ("stt", "cohere-transcribe-2.0-nano"), ("chat", "llama-guard3:1b"),
        ("chat", "gemma4:e4b"), ("tts", "kokoro"),
    }
    assert ("tts", "kokoro", "pf_dora") in pc


async def test_o_bloqueio_do_teste_pega_quem_tenta_sair(so_este_pc, pc, monkeypatch):
    # Sem isto, o teste acima passaria mesmo que o bloqueio não funcionasse.
    monkeypatch.setenv("ONDE_MODERACAO", "nuvem")
    monkeypatch.setenv("OPENAI_API_KEY", "teste")
    o = await servicos.professor("local").turno("oi")
    assert o.dizer and "api.openai.com" in so_este_pc


async def test_texto_na_nuvem_com_voz_local(so_este_pc, pc, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "teste")
    monkeypatch.setenv("ONDE_VOZ", "local")
    sessao, _ = opcoes.montar("base", professor=servicos.professor("base"))
    assert "127.0.0.1" in str(sessao.tts._client.base_url)
    assert "api.openai.com" in str(sessao.llm.por_dentro._client.base_url)


def test_resumo_nao_conhece_fornecedor():
    # A limpeza recebe a IA pronta; trocar de modelo não passa por aqui.
    fonte = open(resumo.__file__, encoding="utf-8").read()
    assert "openai" not in fonte.lower()
