"""Supervisor dos serviços locais (item 2.7, PARTE 6 / T17).

Abre um serviço só se ele não estiver no ar, sem janela (`CREATE_NO_WINDOW`), guarda o
stdout/stderr num buffer em memória e em `server/logs/<serviço>.log`, confere o
health em loop e, ao sair, encerra só o que ele próprio abriu.

Estados: `parado`, `subindo`, `no ar`, `caiu` e `externo` (já estava no ar e não foi
aberto pelo painel).
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from collections import deque
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from .services import ServiceSpec
from .winjob import KillOnCloseJob

PARADO, SUBINDO, NO_AR, CAIU, EXTERNO = "parado", "subindo", "no ar", "caiu", "externo"

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_NEW_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
# Linha de acesso de um health check que deu certo (uvicorn): o loop de 1 s geraria
# uma por segundo e empurraria as linhas úteis para fora do buffer. Falhas ficam.
_HEALTH_ACCESS = re.compile(r'"GET /(health|api/version)[^"]*" 200')
# Sem proxy: os health checks são sempre em 127.0.0.1.
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http_ok(url: str, timeout: float = 2.0) -> bool:
    """True se a URL respondeu 2xx em até `timeout` segundos."""
    try:
        with _opener.open(url, timeout=timeout) as r:
            return 200 <= r.status < 300
    except Exception:  # noqa: BLE001 — qualquer falha é "fora do ar"
        return False


def kill_tree(proc: subprocess.Popen) -> None:
    """Mata o processo e os filhos (o python.exe de um venv é um lançador que abre
    o python de verdade como filho; o uvicorn pode ter mais filhos)."""
    if proc.poll() is None:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                           capture_output=True, creationflags=_NO_WINDOW)
        else:
            proc.kill()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()


class _Service:
    def __init__(self, spec: ServiceSpec, log_dir: Path, log_lines: int) -> None:
        self.spec = spec
        self.log_path = log_dir / f"{spec.name}.log"
        self.buf: deque[str] = deque(maxlen=log_lines)
        self.proc: subprocess.Popen | None = None
        self.own = False
        self.state = PARADO
        self.error: str | None = None
        self.note: str | None = None
        self.up_since: float | None = None
        self.ever_up = False   # respondeu desde que foi aberto (ou visto, se externo)
        self.stopping = False
        # Uma ação por vez em cada serviço (dois "Iniciar" não abrem duas cópias).
        self.op = threading.RLock()
        # Muda a cada abertura/parada: um health check colhido antes é descartado.
        self.gen = 0


class Supervisor:
    def __init__(
        self,
        specs: Iterable[ServiceSpec],
        log_dir: Path,
        *,
        check: Callable[[str], bool] = http_ok,
        poll_interval: float = 1.0,
        deps_timeout: float = 120.0,
        log_lines: int = 500,
    ) -> None:
        self.specs = {s.name: s for s in specs}
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self._svc = {n: _Service(s, self.log_dir, log_lines) for n, s in self.specs.items()}
        self._check = check
        self._poll = poll_interval
        self._deps_timeout = deps_timeout
        self._lock = threading.RLock()
        self._job = KillOnCloseJob()
        self._stop_evt = threading.Event()
        self._monitor: threading.Thread | None = None
        self._closed = False

    # ── Ciclo de vida ──────────────────────────────────────────────────────
    def start_monitor(self) -> None:
        with self._lock:
            if self._monitor is None and not self._closed:
                self._monitor = threading.Thread(target=self._monitor_loop, daemon=True,
                                                 name="health-monitor")
                self._monitor.start()

    def start_all(self) -> None:
        """Sobe tudo em background: primeiro quem não depende de ninguém; os outros
        (o servidor) quando as dependências responderem ou após `deps_timeout`."""
        threading.Thread(target=self._start_all, daemon=True, name="start-all").start()

    def _start_all(self) -> None:
        self.start_monitor()
        first = [n for n, s in self.specs.items() if not s.after]
        later = [n for n, s in self.specs.items() if s.after]
        for n in first:
            self.start(n)
        for n in later:
            deps = self.specs[n].after
            deadline = time.monotonic() + self._deps_timeout
            while not self._stop_evt.is_set() and time.monotonic() < deadline:
                waiting = [d for d in deps if d in self._svc and self._svc[d].state == SUBINDO]
                if not waiting:
                    break
                with self._lock:
                    self._svc[n].note = "esperando: " + ", ".join(waiting)
                time.sleep(min(self._poll, 0.5))
            with self._lock:
                self._svc[n].note = None
            if not self._stop_evt.is_set():
                self.start(n)

    def shutdown(self) -> None:
        """Encerra só os processos que o painel abriu (o app de bandeja fica)."""
        with self._lock:
            if self._closed:
                return
            # Depois disto nenhum _spawn abre processo (ele confere _closed sob o lock).
            self._closed = True
            victims = []
            for svc in self._svc.values():
                if svc.own and svc.proc is not None and not svc.spec.detached_app:
                    svc.stopping, svc.state = True, PARADO
                    svc.gen += 1
                    victims.append(svc.proc)
        self._stop_evt.set()
        for proc in victims:
            kill_tree(proc)
        self._job.close()

    # ── Ações por serviço ──────────────────────────────────────────────────
    def start(self, name: str) -> None:
        svc = self._svc[name]
        self.start_monitor()
        with svc.op:
            with self._lock:
                if self._closed:
                    return
                if svc.proc is not None and svc.proc.poll() is None:
                    return  # já aberto pelo painel
            if self._check(svc.spec.health_url):
                with self._lock:
                    svc.own, svc.proc = False, None
                    svc.state, svc.error, svc.ever_up = EXTERNO, None, True
                    svc.up_since = svc.up_since or time.monotonic()
                    svc.gen += 1
                return
            cmd = svc.spec.cmd
            if not cmd or not Path(cmd[0]).exists():
                with self._lock:
                    svc.state = PARADO
                    svc.error = f"não instalado: {cmd[0] if cmd else '(sem comando)'}"
                return
            with self._lock:
                if self._closed:
                    return  # o painel fechou durante o health check
                self._spawn(svc)

    def stop(self, name: str) -> None:
        svc = self._svc[name]
        with svc.op:
            with self._lock:
                if not svc.own or svc.proc is None:
                    if svc.state in (EXTERNO, NO_AR):
                        raise PermissionError(f"{name} foi aberto fora do painel")
                    svc.state = PARADO
                    return
                svc.stopping = True
                svc.gen += 1
                proc = svc.proc
            kill_tree(proc)
            with self._lock:
                svc.proc, svc.own = None, False
                svc.state, svc.up_since, svc.ever_up = PARADO, None, False
                svc.stopping = False
                svc.gen += 1

    def restart(self, name: str) -> None:
        svc = self._svc[name]
        with svc.op:
            with self._lock:
                if not svc.own and svc.state == EXTERNO:
                    raise PermissionError(f"{name} foi aberto fora do painel")
            if svc.own:
                self.stop(name)
            self.start(name)

    # ── Leitura ────────────────────────────────────────────────────────────
    def snapshot(self) -> list[dict]:
        now = time.monotonic()
        with self._lock:
            return [{
                "name": n,
                "label": svc.spec.label,
                "port": svc.spec.port,
                "state": svc.state,
                "pid": svc.proc.pid if svc.own and svc.proc is not None
                and svc.proc.poll() is None else None,
                "own": svc.own,
                "detached": svc.spec.detached_app,
                "uptime_s": round(now - svc.up_since) if svc.up_since is not None else None,
                "error": svc.error,
                "note": svc.note,
            } for n, svc in self._svc.items()]

    def logs(self, name: str, tail: int = 200) -> list[str]:
        svc = self._svc[name]
        ext = svc.spec.external_log
        if ext is not None and ext.exists():
            return _tail_file(ext, tail)
        with self._lock:
            return list(svc.buf)[-tail:]

    # ── Interno ────────────────────────────────────────────────────────────
    def _spawn(self, svc: _Service) -> None:
        spec = svc.spec
        env = os.environ.copy()
        env.update(spec.env_extra)
        env.update({"PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"})
        out = subprocess.DEVNULL if spec.detached_app else subprocess.PIPE
        try:
            proc = subprocess.Popen(
                spec.cmd, cwd=spec.cwd, env=env, stdin=subprocess.DEVNULL,
                stdout=out, stderr=subprocess.STDOUT if out is subprocess.PIPE else out,
                creationflags=_NO_WINDOW | _NEW_GROUP,
            )
        except OSError as e:
            svc.state, svc.error = CAIU, f"não abriu: {e}"
            return
        if not spec.detached_app and not self._job.assign(proc):
            self._log(svc, "[painel] aviso: o processo não entrou no Job; se o painel for "
                           "morto à força, ele pode ficar aberto")
        svc.gen += 1
        svc.proc, svc.own = proc, True
        svc.state, svc.error, svc.up_since, svc.ever_up = SUBINDO, None, None, False
        svc.stopping = False
        self._log(svc, f"=== {datetime.now():%Y-%m-%d %H:%M:%S} aberto pelo painel (pid {proc.pid}) ===")
        if proc.stdout is not None:
            threading.Thread(target=self._reader, args=(svc, proc), daemon=True,
                             name=f"log-{spec.name}").start()

    def _reader(self, svc: _Service, proc: subprocess.Popen) -> None:
        for raw in iter(proc.stdout.readline, b""):
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            if not _HEALTH_ACCESS.search(line):
                self._log(svc, line)
        proc.stdout.close()

    def _log(self, svc: _Service, line: str) -> None:
        with self._lock:
            svc.buf.append(line)
        try:
            with open(svc.log_path, "a", encoding="utf-8", errors="replace") as f:
                f.write(line + "\n")
        except OSError:
            pass

    def _monitor_loop(self) -> None:
        while not self._stop_evt.is_set():
            self.tick()
            self._stop_evt.wait(self._poll)

    def tick(self) -> None:
        """Uma passada de health em todos os serviços, em paralelo (no Windows, uma
        porta fechada leva ~2 s para recusar a conexão)."""
        svcs = list(self._svc.values())
        with self._lock:
            gens = [s.gen for s in svcs]
        with ThreadPoolExecutor(max_workers=len(svcs) or 1) as ex:
            results = list(ex.map(lambda s: self._check(s.spec.health_url), svcs))
        for svc, gen, healthy in zip(svcs, gens, results):
            with self._lock:
                # Abriu ou parou durante o check: o resultado é de outro processo.
                if svc.stopping or self._closed or svc.gen != gen:
                    continue
                self._apply(svc, healthy)

    def _apply(self, svc: _Service, healthy: bool) -> None:
        if healthy:
            svc.state = NO_AR if svc.own else EXTERNO
            svc.ever_up, svc.error = True, None
            svc.up_since = svc.up_since or time.monotonic()
            return
        svc.up_since = None
        if svc.own:
            rc = svc.proc.poll() if svc.proc is not None else None
            if rc is None and not svc.ever_up:
                svc.state = SUBINDO
            else:
                svc.state = CAIU
                if rc is not None:
                    svc.error = f"o processo saiu (código {rc})"
        elif svc.ever_up:
            svc.state = CAIU


def _tail_file(path: Path, n: int) -> list[str]:
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 64 * 1024))
            data = f.read()
    except OSError:
        return []
    return data.decode("utf-8", errors="replace").splitlines()[-n:]
