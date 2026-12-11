"""Os serviços que o painel coordena (item 2.7, PARTE 6 / T17).

Os comandos, diretórios e variáveis são os mesmos do `Iniciar Robot Server (LAN).bat`
(que continua como plano B). Se um mudar lá, mude aqui também.
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class ServiceSpec:
    name: str
    label: str
    port: int
    health_url: str
    cmd: list[str] | None
    cwd: Path | None = None
    env_extra: dict[str, str] = field(default_factory=dict)
    # Serviços que precisam responder antes deste subir (o servidor confere e
    # aquece os três no boot; um serviço ainda carregando sairia "fora do ar").
    after: list[str] = field(default_factory=list)
    # App de bandeja (Ollama): continua aberto quando o painel fecha.
    detached_app: bool = False
    # Log que o próprio app escreve (o Ollama não usa stdout).
    external_log: Path | None = None


def default_specs(root: Path, env: Mapping[str, str] | None = None) -> list[ServiceSpec]:
    env = os.environ if env is None else env
    root = Path(root)
    server = root / "server"
    stt_dir = server / "sidecars" / "stt"
    kokoro_dir = Path(env.get("USERPROFILE", str(Path.home()))) / "Kokoro-FastAPI"
    local_app = Path(env.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    return [
        ServiceSpec(
            name="stt",
            label="STT (Cohere Transcribe)",
            port=8001,
            health_url="http://127.0.0.1:8001/health",
            cmd=[str(stt_dir / ".venv-stt" / "Scripts" / "python.exe"), "-m", "uvicorn",
                 "app:app", "--host", "127.0.0.1", "--port", "8001"],
            cwd=stt_dir,
        ),
        ServiceSpec(
            name="kokoro",
            label="TTS (Kokoro)",
            port=8880,
            health_url="http://127.0.0.1:8880/health",
            cmd=[str(kokoro_dir / ".venv" / "Scripts" / "python.exe"), "-m", "uvicorn",
                 "api.src.main:app", "--host", "127.0.0.1", "--port", "8880"],
            cwd=kokoro_dir,
            # As mesmas variáveis do :start_kokoro do .bat (vindas do start-gpu.ps1).
            env_extra={
                "PHONEMIZER_ESPEAK_LIBRARY": r"C:\Program Files\eSpeak NG\libespeak-ng.dll",
                "PROJECT_ROOT": str(kokoro_dir),
                "USE_GPU": "true",
                "PYTHONPATH": f"{kokoro_dir};{kokoro_dir / 'api'}",
                "MODEL_DIR": "src/models",
                "VOICES_DIR": "src/voices/v1_0",
                "WEB_PLAYER_PATH": str(kokoro_dir / "web"),
            },
        ),
        ServiceSpec(
            name="ollama",
            label="LLM e moderação (Ollama)",
            port=11434,
            health_url="http://127.0.0.1:11434/api/version",
            # O app de bandeja sobe o "ollama serve" sozinho.
            cmd=[str(local_app / "Programs" / "Ollama" / "ollama app.exe")],
            detached_app=True,
            external_log=local_app / "Ollama" / "server.log",
        ),
        ServiceSpec(
            name="server",
            label="Servidor do robô",
            port=8000,
            health_url="http://127.0.0.1:8000/health",
            cmd=[str(server / ".venv" / "Scripts" / "python.exe"), "-m", "uvicorn",
                 "app.main:app", "--host", "0.0.0.0", "--port", "8000"],
            cwd=server,
            env_extra={"MDNS_ENABLED": "true"},
            after=["stt", "kokoro", "ollama"],
        ),
    ]
