"""Painel de serviços: `python -m launcher` (de `server/`, no venv do servidor).

O `Iniciar Robot Server (painel).bat` roda com `pythonw` (sem janela). Se o painel
já estiver aberto (porta 8090 ocupada), só abre o navegador nele.
"""
from __future__ import annotations

import socket
import sys
import threading
import time
import webbrowser
from collections.abc import Callable
from pathlib import Path

import uvicorn

from .app import HOST, PORT, create_app
from .services import default_specs
from .supervisor import Supervisor

ROOT = Path(__file__).resolve().parents[2]  # raiz do repositório


def port_in_use(host: str, port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex((host, port)) == 0


def ensure_streams(log_dir: Path) -> None:
    """Com `pythonw` não há console (stdout/stderr são None): manda para painel.log."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    log_dir.mkdir(parents=True, exist_ok=True)
    f = open(log_dir / "painel.log", "a", encoding="utf-8", errors="replace", buffering=1)  # noqa: SIM115
    if sys.stdout is None:
        sys.stdout = f
    if sys.stderr is None:
        sys.stderr = f


def _open_when_up(url: str, open_browser: Callable[[str], object]) -> None:
    for _ in range(100):
        if port_in_use(HOST, PORT):
            open_browser(url)
            return
        time.sleep(0.2)


def main(
    *,
    open_browser: Callable[[str], object] = webbrowser.open,
    serve: Callable[[uvicorn.Server], object] | None = None,
    root: Path = ROOT,
) -> int:
    log_dir = Path(root) / "server" / "logs"
    ensure_streams(log_dir)
    url = f"http://{HOST}:{PORT}"
    if port_in_use(HOST, PORT):
        print(f"[PAINEL] Já está aberto em {url}; abrindo o navegador.")
        open_browser(url)
        return 0
    supervisor = Supervisor(default_specs(Path(root)), log_dir)
    holder: dict[str, uvicorn.Server] = {}

    def stop_panel() -> None:
        holder["server"].should_exit = True  # o lifespan encerra o supervisor

    app = create_app(supervisor, on_exit=stop_panel)
    server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=PORT, log_level="warning"))
    holder["server"] = server
    threading.Thread(target=_open_when_up, args=(url, open_browser), daemon=True).start()
    print(f"[PAINEL] Abrindo em {url}")
    (serve or (lambda s: s.run()))(server)
    return 0


if __name__ == "__main__":
    sys.exit(main())
