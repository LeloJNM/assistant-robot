"""WebSocket /esp32/voice — transporte único ESP↔servidor.

Sobe: uma mensagem BINARY = WAV completo (16 kHz mono 16-bit).
Desce: eventos TEXT (status/transcription/token/tts_start/tts_done/done/error/config)
       + BINARY PCM16 16 kHz por frase.

Mantém um `ConnectionHub` device_id → websockets para o push de config ao vivo
(usado pelo PUT /devices/{id}/config quando o app altera a configuração).

Só tokens com `scope="device"` (ver `auth.py`) podem abrir esta conexão — um token
de admin (Fase 1) não fala o protocolo de áudio do device.
"""
from __future__ import annotations

import jwt
from fastapi import WebSocket, WebSocketDisconnect

from ..auth import verify_token
from ..models import DeviceConfig
from ..pipeline.orchestrator import run_pipeline


class ConnectionHub:
    def __init__(self) -> None:
        self._conns: dict[str, set[WebSocket]] = {}

    def register(self, device_id: str, ws: WebSocket) -> None:
        self._conns.setdefault(device_id, set()).add(ws)

    def unregister(self, device_id: str, ws: WebSocket) -> None:
        conns = self._conns.get(device_id)
        if conns:
            conns.discard(ws)
            if not conns:
                self._conns.pop(device_id, None)

    async def push_config(self, device_id: str, config: DeviceConfig) -> None:
        payload = {"type": "config", **config.model_dump()}
        for ws in list(self._conns.get(device_id, set())):
            try:
                await ws.send_json(payload)
            except Exception:
                pass


# Singleton compartilhado com o router REST.
hub = ConnectionHub()


async def voice_endpoint(websocket: WebSocket) -> None:
    token = websocket.query_params.get("token", "")
    device_id_hint = websocket.query_params.get("device_id")

    try:
        payload = verify_token(token)
    except jwt.PyJWTError:
        await websocket.close(code=1008)  # policy violation
        return

    if payload.scope != "device":
        await websocket.close(code=1008)
        return
    device_id = payload.subject

    # O device_id do path deve bater com o do token (defesa em profundidade).
    if device_id_hint and device_id_hint != device_id:
        await websocket.close(code=1008)
        return

    await websocket.accept()
    hub.register(device_id, websocket)
    print(f"[WS] {device_id} conectado")

    app = websocket.app
    history: list[dict[str, str]] = []

    try:
        while True:
            msg = await websocket.receive()
            if msg["type"] == "websocket.disconnect":
                break

            wav = msg.get("bytes")
            if wav is None:
                # Frames de texto do device não são esperados no protocolo atual.
                continue

            config = await app.state.store.get_config(device_id)
            async for ev in run_pipeline(
                app.state.client,
                device_id,
                wav,
                config,
                app.state.context_provider,
                app.state.moderation,
                history,
            ):
                if ev["kind"] == "text":
                    await websocket.send_json(ev["data"])
                else:
                    await websocket.send_bytes(ev["data"])
    except WebSocketDisconnect:
        pass
    finally:
        hub.unregister(device_id, websocket)
        print(f"[WS] {device_id} desconectado")
