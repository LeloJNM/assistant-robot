"""Cliente de teste WS standalone para o pipeline de voz (checklist 0.3).

Fica fora de `server/app/` de propósito: não é parte do servidor, é só uma
ferramenta manual de bring-up para exercitar o pipeline contra a OpenAI real.

Fluxo:
  1. POST /auth/device (auto-pareamento via DEVICE_SHARED_SECRET) -> JWT.
  2. Sintetiza um WAV de entrada (fala em PT-BR) via OpenAI TTS -- não existe
     nenhum WAV de teste no repo, então geramos um com a própria API real
     (decisão tomada com o usuário nesta sessão).
  3. Abre WS /esp32/voice?token=...&device_id=... e manda o WAV como BINARY.
  4. Loga os eventos TEXT (status/transcription/token/tts_start/tts_done/
     done/error) e junta os frames PCM16 BINARY entre tts_start/tts_done em
     um .wav por frase, mais um combinado com a resposta inteira.

Uso (a partir da raiz do repo, mesmo padrão de `uvicorn server.app.main:app`
usado no bring-up do item 0.2; servidor já precisa estar rodando):
  server/.venv/Scripts/python.exe -m server.scripts.ws_voice_test_client
  server/.venv/Scripts/python.exe -m server.scripts.ws_voice_test_client --text "Quanto é 7 vezes 8?"
"""
from __future__ import annotations

import argparse
import asyncio
import io
import json
import sys
import wave
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8")

import httpx
import websockets
from dotenv import load_dotenv

_SERVER_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _SERVER_DIR.parent
load_dotenv(_SERVER_DIR / ".env")

if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from openai import AsyncOpenAI  # noqa: E402

from server.app.config import settings  # noqa: E402
from server.app.pipeline.providers import Providers  # noqa: E402
from server.app.pipeline.transcode import resample_pcm16  # noqa: E402

DEFAULT_PHRASE = "Oi! Você pode me explicar rapidinho o que é fotossíntese?"
OUTPUT_DIR = Path(__file__).resolve().parent / "output"


def _pcm_to_wav_bytes(pcm16_bytes: bytes, sample_rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16_bytes)
    return buf.getvalue()


def _write_wav(path: Path, pcm16_bytes: bytes, sample_rate: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_pcm_to_wav_bytes(pcm16_bytes, sample_rate))


async def _synthesize_input_wav(client: AsyncOpenAI, text: str, voice: str) -> bytes:
    """Gera o WAV 'de entrada' (fala simulada do usuário) via OpenAI TTS real.

    Pede PCM 24 kHz (mesmo formato usado em tts.py) e reamostra para
    16 kHz mono 16-bit -- o formato que o protocolo WS espera subir.
    """
    providers = Providers.openai(client)  # respeita TTS_BASE_URL
    async with providers.tts_client.audio.speech.with_streaming_response.create(
        model=settings.tts_model,
        voice=providers.resolve_voice(voice),
        input=text,
        response_format="pcm",
        extra_body=providers.tts_extra_body,
    ) as resp:
        chunks = [chunk async for chunk in resp.iter_bytes()]
    pcm24k = b"".join(chunks)
    pcm16k = resample_pcm16(pcm24k)
    return _pcm_to_wav_bytes(pcm16k, settings.output_sample_rate)


async def _get_device_token(http: httpx.AsyncClient, http_base: str, device_id: str) -> str:
    resp = await http.post(
        f"{http_base}/auth/device",
        json={"device_id": device_id, "device_secret": settings.device_shared_secret},
    )
    resp.raise_for_status()
    return resp.json()["access_token"]


async def _run_ws(ws_url: str, wav_bytes: bytes, out_dir: Path) -> None:
    async with websockets.connect(ws_url, max_size=None) as ws:
        await ws.send(wav_bytes)

        sentence_idx = 0
        current_pcm: list[bytes] = []
        all_pcm: list[bytes] = []
        in_speech = False

        while True:
            raw = await ws.recv()

            if isinstance(raw, (bytes, bytearray)):
                if not in_speech:
                    print(f"[WARN] frame binário fora de tts_start/tts_done ({len(raw)} bytes), ignorando")
                    continue
                current_pcm.append(raw)
                all_pcm.append(raw)
                continue

            event = json.loads(raw)
            print(f"[EVENT] {event}")
            kind = event.get("type")

            if kind == "tts_start":
                in_speech = True
                current_pcm = []
            elif kind == "tts_done":
                in_speech = False
                if current_pcm:
                    sentence_idx += 1
                    pcm = b"".join(current_pcm)
                    path = out_dir / f"reply_{sentence_idx:02d}.wav"
                    _write_wav(path, pcm, settings.output_sample_rate)
                    print(f"    [SAVED] {path} ({len(pcm)} bytes PCM)")
                current_pcm = []
            elif kind == "done":
                break

        if all_pcm:
            combined = out_dir / "reply_combined.wav"
            pcm = b"".join(all_pcm)
            _write_wav(combined, pcm, settings.output_sample_rate)
            print(f"[SAVED] {combined} ({len(pcm)} bytes PCM total)")
        else:
            print("[WARN] nenhum áudio de resposta recebido")


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--http-base", default=f"http://localhost:{settings.port}")
    parser.add_argument("--ws-base", default=f"ws://localhost:{settings.port}")
    parser.add_argument("--device-id", default="test-ws-client-0-3")
    parser.add_argument("--text", default=DEFAULT_PHRASE, help="Frase PT-BR sintetizada como fala de entrada")
    parser.add_argument("--voice", default=settings.default_voice, help="Voz da OpenAI usada para sintetizar a ENTRADA")
    parser.add_argument("--out-dir", default=str(OUTPUT_DIR))
    args = parser.parse_args()

    if not settings.openai_api_key:
        raise SystemExit("OPENAI_API_KEY vazio em server/.env — não dá pra sintetizar o WAV de entrada.")
    if not settings.device_shared_secret:
        raise SystemExit("DEVICE_SHARED_SECRET vazio em server/.env — necessário para auto-pareamento.")

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    client = AsyncOpenAI(api_key=settings.openai_api_key)

    try:
        print(f"[1/3] Sintetizando WAV de entrada via {settings.tts_model} (voice={args.voice}): {args.text!r}")
        wav_bytes = await _synthesize_input_wav(client, args.text, args.voice)
        input_path = out_dir / "input.wav"
        input_path.write_bytes(wav_bytes)
        print(f"      -> {input_path} ({len(wav_bytes)} bytes)")

        print(f"[2/3] POST {args.http_base}/auth/device (device_id={args.device_id})")
        async with httpx.AsyncClient() as http:
            token = await _get_device_token(http, args.http_base, args.device_id)
        print("      -> token obtido")

        ws_url = f"{args.ws_base}/esp32/voice?token={token}&device_id={args.device_id}"
        print(f"[3/3] Conectando {ws_url.split('?')[0]} e enviando o WAV...")
        await _run_ws(ws_url, wav_bytes, out_dir)
    finally:
        await client.close()

    print(f"\nConcluído. Ouça os .wav gerados em {out_dir}")


if __name__ == "__main__":
    asyncio.run(main())
