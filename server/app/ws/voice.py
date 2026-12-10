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

import asyncio
import json
import re
import time
from pathlib import Path

import jwt
from fastapi import WebSocket, WebSocketDisconnect

from ..auth import verify_token
from ..config import settings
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

    def is_online(self, device_id: str) -> bool:
        """True se há ao menos um WebSocket vivo para o device.

        Fonte da verdade do estado 'conectado' (design 2026-07-21). Singleton
        EM PROCESSO: com multi-worker o WS e o REST caem em processos diferentes
        e isto passa a mentir — premissa documentada, fora de escopo resolver.
        """
        return bool(self._conns.get(device_id))

    async def push_config(self, device_id: str, config: DeviceConfig, rev: int) -> None:
        """Empurra a config nova para o device, carregando o `rev` que o ACK
        devolve para casar com o PUT que originou o push (design 2026-07-21)."""
        payload = {"type": "config", "rev": rev, **config.model_dump()}
        for ws in list(self._conns.get(device_id, set())):
            try:
                await ws.send_json(payload)
            except Exception:
                pass


class AckWaiter:
    """Casa cada push de config com o ACK do device por (device_id, rev).

    Responsabilidade única, separada do ConnectionHub (que só empurra). Cada PUT
    online gera um `rev` monotônico por device, faz o push com esse rev e espera
    o Future correspondente; o device devolve o mesmo rev e o voice_endpoint o
    resolve. Dois saves em sequência têm revs distintos e Futures distintos, sem
    corrida. Singleton EM PROCESSO (premissa de processo único do design).
    """

    def __init__(self) -> None:
        self._revs: dict[str, int] = {}
        self._pending: dict[tuple[str, int], asyncio.Future[str]] = {}

    def next_rev(self, device_id: str) -> int:
        rev = self._revs.get(device_id, 0) + 1
        self._revs[device_id] = rev
        return rev

    async def wait(self, device_id: str, rev: int, timeout: float) -> str:
        """Registra um Future sob (device_id, rev) e espera com timeout.

        'applied' se o ACK chegar a tempo; 'no_ack' no estouro. O registro é
        SEMPRE limpo no finally — inclusive no timeout, para um ACK atrasado
        (device respondendo tarde) não resolver um Future de outro save.
        """
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[str] = loop.create_future()
        self._pending[(device_id, rev)] = fut
        try:
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            return "no_ack"
        finally:
            self._pending.pop((device_id, rev), None)

    def resolve(self, device_id: str, rev: int) -> None:
        fut = self._pending.get((device_id, rev))
        if fut is not None and not fut.done():
            fut.set_result("applied")


# Singletons compartilhados com o router REST (premissa de processo único).
hub = ConnectionHub()
waiter = AckWaiter()


def _dispatch_device_text(app, device_id: str, text: str) -> None:
    """Roteia um frame de texto do device por `type` (design 2026-07-21).

    `telemetry` → bateria (como antes, 2.4); `config_ack` → resolve a espera do
    PUT. Qualquer outra coisa (ou lixo não-JSON) é ignorada em silêncio: um frame
    ruim não pode derrubar a conexão de voz. O ACK sem `rev` (compat de firmware
    antigo) é tratado como não-correlacionável e apenas ignorado.
    """
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return
    if not isinstance(data, dict):
        return
    mtype = data.get("type")
    if mtype == "telemetry":
        volts = parse_battery_message(text)
        if volts is not None:
            app.state.telemetry.record_battery(device_id, volts, now=time.monotonic())
    elif mtype == "config_ack":
        rev = data.get("rev")
        if isinstance(rev, int):
            waiter.resolve(device_id, rev)


def _record_wav(folder: Path, device_id: str, wav: bytes) -> Path | None:
    """Salva o WAV recebido para o benchmark (item 2.7, PARTE 4).

    Nome `<device_id>_<AAAAMMDD-HHMMSS>.wav`; dois turnos no mesmo segundo
    ganham o sufixo `-1`, `-2`... em vez de se sobrescreverem. Uma falha de
    disco só vira log: gravar a amostra nunca derruba o turno.
    """
    try:
        folder.mkdir(parents=True, exist_ok=True)
        # O device_id vem do token (o auto-pair não valida o formato): só letras,
        # dígitos, `_` e `-` entram no nome, para nada ser gravado fora da pasta.
        safe_id = re.sub(r"[^\w-]", "_", device_id)
        base = f"{safe_id}_{time.strftime('%Y%m%d-%H%M%S')}"
        path = folder / f"{base}.wav"
        n = 0
        while path.exists():
            n += 1
            path = folder / f"{base}-{n}.wav"
        path.write_bytes(wav)
        print(f"[BENCH] WAV gravado: {path}")
        return path
    except OSError as exc:
        print(f"[BENCH] falha ao gravar o WAV em {folder}: {exc}")
        return None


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
                # Frames de texto do device despachados por `type` (design
                # 2026-07-21): telemetria de bateria (2.4) e config_ack. Lixo é
                # ignorado em silêncio — não derruba a conexão de voz.
                _dispatch_device_text(app, device_id, msg.get("text") or "")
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
            if settings.bench_record_dir:
                _record_wav(Path(settings.bench_record_dir), device_id, wav)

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
        # Teardown da sessão Realtime persistente por-conexão (design 2026-07-21):
        # os motores stateful expõem `close_device` para fechar o socket vivo do
        # device. Duck-typing sobre os engines conhecidos — o discreto (stateless)
        # simplesmente não tem o método, então nada acontece nele.
        for eng in app.state.engines.values():
            closer = getattr(eng, "close_device", None)
            if closer is not None:
                try:
                    await closer(device_id)
                except Exception as exc:  # teardown nunca derruba o desligamento
                    print(f"[WS] falha ao fechar sessão de {device_id}: {exc}")
        hub.unregister(device_id, websocket)
        print(f"[WS] {device_id} desconectado")
