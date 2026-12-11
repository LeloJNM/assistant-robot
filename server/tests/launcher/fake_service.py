"""Serviço falso para os testes do supervisor (T17): um HTTP mínimo com /health.

Uso: python fake_service.py --port N [--delay S] [--crash-after S] [--child]
- --delay: espera S segundos antes de ouvir (simula o modelo carregando);
- --crash-after: S segundos depois de ouvir, sai com código 1 (simula uma queda);
- --child: sobe um neto (`python -c sleep`) e imprime o PID dele (testa a árvore).
"""
from __future__ import annotations

import argparse
import http.server
import os
import subprocess
import sys
import threading
import time


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path == "/health":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"status":"ok","backend":"falso"}')
            # Como o uvicorn: uma linha de acesso por pedido.
            print(f'INFO:     127.0.0.1:1 - "GET /health HTTP/1.1" 200 OK', flush=True)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args):
        pass


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--delay", type=float, default=0.0)
    p.add_argument("--crash-after", type=float, default=None)
    p.add_argument("--child", action="store_true")
    a = p.parse_args()
    if a.child:
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        print(f"neto pid={child.pid}", flush=True)
    time.sleep(a.delay)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", a.port), _Handler)
    print(f"serviço falso ouvindo em :{a.port} (ação, coração)", flush=True)
    print("erro de mentira no stderr", file=sys.stderr, flush=True)
    if a.crash_after is not None:
        threading.Timer(a.crash_after, lambda: os._exit(1)).start()
    srv.serve_forever()


if __name__ == "__main__":
    main()
