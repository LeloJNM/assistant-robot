"""WebSocket /esp32/voice — transporte único ESP↔servidor.

Sobe: uma mensagem BINARY = WAV completo (16 kHz mono 16-bit)
      + TEXT `{"type":"telemetry","battery_volts":<float>}` (checklist 2.4).
Desce: eventos TEXT (status/transcription/token/tts_start/tts_done/done/error/config)
       + BINARY PCM16 16 kHz por frase.

Mantém um `ConnectionHub` device_id → websockets para o push de config ao vivo
(usado pelo PUT /devices/{id}/config quando o app altera a configuração).

Só tokens com `scope="device"` (ver `auth.py`) podem abrir esta conexão — um token
de admin (Fase 1) não fala o protocolo de áudio do device.
"""
from __future__ import annotations

import time

import jwt
from fastapi import WebSocket, WebSocketDisconnect

from ..auth import verify_token
from ..devices.telemetry import parse_battery_message
from ..models import DeviceConfig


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
                # Frames de texto do device: hoje só telemetria (checklist 2.4).
                # Envelope genérico de propósito — o 2.6 acrescenta campo em vez
                # de inventar uma mensagem nova. Qualquer coisa que não seja uma
                # telemetria válida é ignorada em silêncio: lixo vindo do device
                # não pode derrubar a conexão de voz.
                volts = parse_battery_message(msg.get("text") or "")
                if volts is not None:
                    app.state.telemetry.record_battery(
                        device_id, volts, now=time.monotonic()
                    )
                continue

            # Marco zero do lado do servidor: o WAV inteiro já chegou. Tudo que
            # veio antes (VAD, montagem do WAV, upload) só aparece no log serial
            # do device — é justamente o trecho que o 2.2 precisa medir.
            turn_t0 = time.monotonic()
            wav_seconds = len(wav) / 32000.0  # 16 kHz mono 16-bit
            print(
                f"[TIMING] WS WAV recebido: {len(wav)} bytes "
                f"({wav_seconds:.2f}s de áudio)"
            )

            config = await app.state.store.get_config(device_id)
            # Escolhe o motor de voz POR TURNO a partir da config do device
            # (checklist 2.6): "discrete" ou "realtime". O RealtimeEngine lê
            # config.realtime_model sozinho dentro do run_turn, então trocar de
            # modelo é só editar a config — nenhum motor novo por modelo. O campo
            # já foi validado no PUT; aqui um valor inesperado cairia no discreto.
            engine = app.state.engines.get(
                config.voice_engine, app.state.engines["discrete"]
            )
            first_pcm = True
            async for ev in engine.run_turn(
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
                    if first_pcm:
                        # Métrica governante do lado do servidor: do WAV completo
                        # ao primeiro byte de áudio saindo pelo socket.
                        print(
                            "[TIMING] WS primeiro PCM enviado: "
                            f"{time.monotonic() - turn_t0:.2f}s após o WAV"
                        )
                        first_pcm = False
                    await websocket.send_bytes(ev["data"])
            print(
                f"[TIMING] WS turno completo: {time.monotonic() - turn_t0:.2f}s "
                "(WAV recebido -> done)"
            )
    except WebSocketDisconnect:
        pass
    finally:
        hub.unregister(device_id, websocket)
        print(f"[WS] {device_id} desconectado")
