"""Supervisor de serviços do painel (item 2.7, PARTE 6 / T17).

Processos falsos (`fake_service.py`), sem GPU: cada teste sobe HTTPs mínimos em
portas livres e confere as transições de estado, os logs e o encerramento.
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from launcher.services import ServiceSpec, default_specs
from launcher.supervisor import Supervisor, http_ok, kill_tree

FAKE = Path(__file__).with_name("fake_service.py")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def fake_spec(name: str, port: int, *extra: str, after=(), detached=False) -> ServiceSpec:
    return ServiceSpec(
        name=name,
        label=name.upper(),
        port=port,
        health_url=f"http://127.0.0.1:{port}/health",
        cmd=[sys.executable, str(FAKE), "--port", str(port), *extra],
        after=list(after),
        detached_app=detached,
    )


def wait_for(cond, timeout: float = 15.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def pid_alive(pid: int) -> bool:
    out = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True
    ).stdout
    return str(pid) in out


@pytest.fixture
def make_sup(tmp_path):
    sups: list[Supervisor] = []

    def make(specs, **kw):
        kw.setdefault("poll_interval", 0.1)
        sup = Supervisor(specs, log_dir=tmp_path / "logs", **kw)
        sups.append(sup)
        return sup

    yield make
    for s in sups:
        s.shutdown()


def state(sup: Supervisor, name: str) -> str:
    return next(s["state"] for s in sup.snapshot() if s["name"] == name)


def test_service_already_up_is_external_and_not_spawned(make_sup):
    port = free_port()
    outside = subprocess.Popen([sys.executable, str(FAKE), "--port", str(port)])
    try:
        assert wait_for(lambda: http_ok(f"http://127.0.0.1:{port}/health"))
        sup = make_sup([fake_spec("stt", port)])
        sup.start("stt")
        snap = sup.snapshot()[0]
        assert snap["state"] == "externo"
        assert snap["own"] is False and snap["pid"] is None
    finally:
        kill_tree(outside)  # o python do venv é um lançador: mata a árvore


def test_spawned_service_goes_from_starting_to_up(make_sup):
    port = free_port()
    sup = make_sup([fake_spec("stt", port, "--delay", "1.0")])
    sup.start("stt")
    assert state(sup, "stt") == "subindo"
    assert wait_for(lambda: state(sup, "stt") == "no ar")
    snap = sup.snapshot()[0]
    assert snap["own"] is True and snap["pid"] and snap["uptime_s"] is not None


def test_logs_keep_accents_in_memory_and_in_file(make_sup, tmp_path):
    port = free_port()
    sup = make_sup([fake_spec("kokoro", port)])
    sup.start("kokoro")
    assert wait_for(lambda: any("coração" in l for l in sup.logs("kokoro")))
    assert any("stderr" in l for l in sup.logs("kokoro"))
    assert wait_for(
        lambda: "coração" in (tmp_path / "logs" / "kokoro.log").read_text(encoding="utf-8")
    )


def test_crashed_process_is_down_and_restart_brings_it_back(make_sup):
    port = free_port()
    sup = make_sup([fake_spec("stt", port, "--crash-after", "0.8")])
    sup.start("stt")
    assert wait_for(lambda: state(sup, "stt") == "no ar")
    assert wait_for(lambda: state(sup, "stt") == "caiu")
    assert sup.snapshot()[0]["pid"] is None  # não mostra o PID de um processo morto
    # Sem o --crash-after, o restart deixa o serviço de pé.
    sup.specs["stt"].cmd = fake_spec("stt", port).cmd
    sup.restart("stt")
    assert wait_for(lambda: state(sup, "stt") == "no ar")


def test_external_service_that_goes_down_turns_red_and_start_reopens_it(make_sup):
    port = free_port()
    outside = subprocess.Popen([sys.executable, str(FAKE), "--port", str(port)])
    assert wait_for(lambda: http_ok(f"http://127.0.0.1:{port}/health"))
    sup = make_sup([fake_spec("ollama", port)])
    sup.start("ollama")
    sup.start_monitor()
    assert state(sup, "ollama") == "externo"
    kill_tree(outside)
    assert wait_for(lambda: state(sup, "ollama") == "caiu")
    sup.restart("ollama")
    assert wait_for(lambda: state(sup, "ollama") == "no ar")
    assert sup.snapshot()[0]["own"] is True


def test_stop_own_service_goes_to_stopped(make_sup):
    port = free_port()
    sup = make_sup([fake_spec("stt", port)])
    sup.start("stt")
    assert wait_for(lambda: state(sup, "stt") == "no ar")
    sup.stop("stt")
    assert wait_for(lambda: state(sup, "stt") == "parado")
    assert not http_ok(f"http://127.0.0.1:{port}/health")


def test_stop_external_service_is_refused(make_sup):
    port = free_port()
    outside = subprocess.Popen([sys.executable, str(FAKE), "--port", str(port)])
    try:
        assert wait_for(lambda: http_ok(f"http://127.0.0.1:{port}/health"))
        sup = make_sup([fake_spec("ollama", port)])
        sup.start("ollama")
        with pytest.raises(PermissionError):
            sup.stop("ollama")
        assert http_ok(f"http://127.0.0.1:{port}/health")
    finally:
        kill_tree(outside)  # o python do venv é um lançador: mata a árvore


def test_missing_executable_stays_stopped_with_error(make_sup, tmp_path):
    spec = fake_spec("kokoro", free_port())
    spec.cmd = [str(tmp_path / "nao-existe" / "python.exe")]
    sup = make_sup([spec])
    sup.start("kokoro")
    snap = sup.snapshot()[0]
    assert snap["state"] == "parado"
    assert "não instalado" in snap["error"]


def test_server_waits_for_its_dependencies(make_sup):
    dep_port, srv_port = free_port(), free_port()
    sup = make_sup([
        fake_spec("stt", dep_port, "--delay", "1.5"),
        fake_spec("server", srv_port, after=["stt"]),
    ], deps_timeout=20)
    sup.start_all()
    assert wait_for(lambda: state(sup, "stt") == "subindo")
    assert state(sup, "server") == "parado"
    assert wait_for(lambda: state(sup, "stt") == "no ar")
    assert wait_for(lambda: state(sup, "server") == "no ar")


def test_shutdown_kills_own_tree_but_not_external_nor_detached_apps(make_sup):
    ext_port, own_port, app_port = free_port(), free_port(), free_port()
    tray_pid = None
    outside = subprocess.Popen([sys.executable, str(FAKE), "--port", str(ext_port)])
    try:
        assert wait_for(lambda: http_ok(f"http://127.0.0.1:{ext_port}/health"))
        sup = make_sup([
            fake_spec("ollama", ext_port),
            fake_spec("stt", own_port, "--child"),
            fake_spec("tray", app_port, detached=True),
        ])
        for n in ("ollama", "stt", "tray"):
            sup.start(n)
        assert wait_for(lambda: state(sup, "stt") == "no ar" and state(sup, "tray") == "no ar")
        assert wait_for(lambda: any("neto pid=" in l for l in sup.logs("stt")))
        grandchild = int(next(l for l in sup.logs("stt") if "neto pid=" in l).split("=")[1])
        tray_pid = sup.snapshot()[2]["pid"]
        sup.shutdown()
        assert wait_for(lambda: not http_ok(f"http://127.0.0.1:{own_port}/health"))
        assert wait_for(lambda: not pid_alive(grandchild))
        assert http_ok(f"http://127.0.0.1:{ext_port}/health")
        assert http_ok(f"http://127.0.0.1:{app_port}/health")
    finally:
        kill_tree(outside)  # o python do venv é um lançador: mata a árvore
        if tray_pid:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(tray_pid)], capture_output=True)


def test_children_die_when_the_job_handle_closes():
    """Painel morto pelo Gerenciador de Tarefas: o SO fecha o handle do Job e mata os filhos."""
    from launcher.winjob import KillOnCloseJob

    job = KillOnCloseJob()
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    job.assign(p)
    job.close()
    assert wait_for(lambda: p.poll() is not None, timeout=5)


def test_default_specs_match_the_lan_bat(tmp_path):
    env = {"USERPROFILE": str(tmp_path / "u"), "LOCALAPPDATA": str(tmp_path / "la")}
    specs = {s.name: s for s in default_specs(tmp_path / "repo", env)}
    assert list(specs) == ["stt", "kokoro", "ollama", "server"]
    assert specs["stt"].health_url == "http://127.0.0.1:8001/health"
    assert specs["stt"].cmd[0].endswith(os.path.join(".venv-stt", "Scripts", "python.exe"))
    assert specs["stt"].cwd == tmp_path / "repo" / "server" / "sidecars" / "stt"
    assert specs["kokoro"].health_url == "http://127.0.0.1:8880/health"
    assert specs["kokoro"].cwd == tmp_path / "u" / "Kokoro-FastAPI"
    assert specs["kokoro"].env_extra["USE_GPU"] == "true"
    assert "api.src.main:app" in specs["kokoro"].cmd
    assert specs["ollama"].health_url == "http://127.0.0.1:11434/api/version"
    assert specs["ollama"].detached_app is True
    assert specs["ollama"].cmd == [str(tmp_path / "la" / "Programs" / "Ollama" / "ollama app.exe")]
    srv = specs["server"]
    assert srv.health_url == "http://127.0.0.1:8000/health"
    assert srv.env_extra["MDNS_ENABLED"] == "true"
    assert srv.after == ["stt", "kokoro", "ollama"]
    assert srv.cmd[-4:] == ["--host", "0.0.0.0", "--port", "8000"]


def test_health_checks_run_in_parallel(make_sup):
    """No Windows, conectar numa porta fechada leva ~2 s; quatro serviços fora do ar
    não podem deixar cada passada do loop em ~8 s."""
    def slow_check(url):
        time.sleep(0.5)
        return False

    sup = make_sup([fake_spec(f"s{i}", free_port()) for i in range(4)], check=slow_check)
    t = time.monotonic()
    sup.tick()
    assert time.monotonic() - t < 1.2


def test_health_check_access_lines_stay_out_of_the_log(make_sup, tmp_path):
    """O health check de 1 s faria o uvicorn logar um "GET /health" por segundo e
    empurrar as linhas úteis para fora do buffer."""
    port = free_port()
    sup = make_sup([fake_spec("stt", port)])
    sup.start("stt")
    assert wait_for(lambda: state(sup, "stt") == "no ar")
    for _ in range(5):
        sup.tick()
    time.sleep(0.5)
    assert any("coração" in l for l in sup.logs("stt"))
    assert not any("GET /health" in l for l in sup.logs("stt"))
    assert "GET /health" not in (tmp_path / "logs" / "stt.log").read_text(encoding="utf-8")


def _spawn_count(sup, name):
    return sum("aberto pelo painel" in l for l in sup.logs(name))


def test_start_racing_shutdown_spawns_nothing(make_sup):
    """Revisão I1: um start() em andamento (health check de ~2 s) não pode abrir um
    processo depois que o shutdown fechou o Job: ele ficaria órfão."""
    import threading
    port = free_port()

    def slow_down(url):
        time.sleep(0.6)
        return False

    sup = make_sup([fake_spec("stt", port)], check=slow_down)
    t = threading.Thread(target=sup.start, args=("stt",))
    t.start()
    time.sleep(0.1)
    sup.shutdown()
    t.join()
    assert _spawn_count(sup, "stt") == 0
    time.sleep(1.0)
    assert not http_ok(f"http://127.0.0.1:{port}/health")


def test_concurrent_starts_open_a_single_process(make_sup):
    """Revisão I2: o Iniciar clicado enquanto o start_all ainda confere o serviço
    não pode abrir uma segunda cópia (o modelo carregaria duas vezes na GPU)."""
    import threading
    port = free_port()
    calls = {"n": 0}

    def slow_check(url):
        calls["n"] += 1
        time.sleep(0.4)
        return http_ok(url)

    sup = make_sup([fake_spec("stt", port)], check=slow_check, poll_interval=60)
    ts = [threading.Thread(target=sup.start, args=("stt",)) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert _spawn_count(sup, "stt") == 1


def test_stale_health_result_does_not_turn_a_stopped_service_red(make_sup):
    """Revisão I3: um check colhido antes do Parar e aplicado depois não pode
    deixar o card como externo/caiu."""
    import threading
    port = free_port()
    sup = make_sup([fake_spec("stt", port)], poll_interval=60)
    sup.start("stt")
    assert wait_for(lambda: http_ok(f"http://127.0.0.1:{port}/health"))

    def slow_true(url):
        time.sleep(0.8)
        return True

    sup._check = slow_true
    t = threading.Thread(target=sup.tick)
    t.start()
    time.sleep(0.1)
    sup._check = http_ok
    sup.stop("stt")
    t.join()
    assert state(sup, "stt") == "parado"
    sup.tick()
    assert state(sup, "stt") == "parado"
