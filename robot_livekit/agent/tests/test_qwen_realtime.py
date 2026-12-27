import base64

import numpy as np
from aiohttp import ClientSession, web

import testar_qwen_realtime as teste
from tutor import config
from tutor.audio import TAXA


async def test_le_a_resposta_no_protocolo_documentado(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SAIDAS", tmp_path)
    recebido = bytearray()

    async def servidor(pedido):
        ws = web.WebSocketResponse()
        await ws.prepare(pedido)
        while len(recebido) < 16000 * 2 * 1.2:
            recebido.extend(base64.b64decode((await ws.receive_json())["audio"]))
        audio = base64.b64encode(np.ones(2400, np.int16).tobytes()).decode()
        await ws.send_json({"type": "conversation.item.input_audio_transcription.completed",
                            "transcript": "oi"})
        await ws.send_json({"type": "response.audio.delta", "delta": audio})
        await ws.send_json({"type": "response.audio_transcript.done", "transcript": "olá"})
        await ws.send_json({"type": "response.done", "response": {"usage": {"total_tokens": 7}}})
        await ws.receive()
        return ws

    app = web.Application()
    app.router.add_get("/", servidor)
    corredor = web.AppRunner(app)
    await corredor.setup()
    local = web.TCPSite(corredor, "127.0.0.1", 0)
    await local.start()
    porta = local._server.sockets[0].getsockname()[1]
    async with ClientSession() as http, http.ws_connect(f"http://127.0.0.1:{porta}/") as ws:
        r = await teste.testar(ws, "02", np.full(TAXA, 5000, np.int16))
        await ws.close()
    await corredor.cleanup()

    assert r["ouviu"] == "oi" and r["disse"] == "olá" and r["respostas"] == 1
    assert 0 < r["espera"] < 1 and r["consumo"] == [{"total_tokens": 7}]
    assert (tmp_path / "qwen-realtime" / "02.wav").exists()
