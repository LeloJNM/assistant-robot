"""Guarda cada medição em saidas/ e monta a tabela que compara as opções."""
from __future__ import annotations

import json
import time
from pathlib import Path
from statistics import median

from .audio import gravar_wav
from . import servicos
from .avaliacao import Avaliacao, resumir
from .config import SAIDAS
from .custos import calcular


def guardar(opcao: str, tipo: str, bruto: dict, pasta: Path = SAIDAS) -> Path:
    """`tipo` diz de onde veio: "gravadas", "sinteticas" ou "microfone"."""
    dados = {k: v for k, v in bruto.items() if k not in ("conversa", "usos")}
    dados |= {
        "opcao": opcao,
        "tipo": tipo,
        "quando": time.strftime("%Y-%m-%d %H:%M"),
        "consumo": [u.model_dump(exclude_defaults=True) for u in bruto["usos"]],
        "custo": calcular(
            bruto["usos"], bruto["segundos"], opcao, servicos.modelos_locais(opcao)
        ),
    }
    destino = pasta / f"{opcao}-{tipo}-{time.strftime('%Y%m%d-%H%M%S')}.json"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
    if bruto.get("conversa") is not None and len(bruto["conversa"]):
        gravar_wav(destino.with_suffix(".wav"), bruto["conversa"])
    return destino


def _numero(valor: float | None, formato: str) -> str:
    return "-" if valor is None else format(valor, formato).replace(".", ",")


def linha(dados: dict) -> str:
    custo = dados["custo"]["brl_por_min"]
    if dados["tipo"] == "microfone":
        esperas = dados["esperas"]
        espera = median(esperas) if esperas else None
        acerto = f"{dados['cortes']} cortes em {len(esperas) + dados['cortes']} respostas"
        paradas, total = dados["interrupcoes"], len(dados["interrupcoes"])
    else:
        r = resumir([Avaliacao(f["acertou"], f["motivo"], f["espera"]) for f in dados["frases"]])
        espera, acerto = r["espera_mediana"], f"{r['acertos']} de {r['total']}"
        total = len(dados["interrupcoes"])
        paradas = [t for t in dados["interrupcoes"] if t is not None]
    parada = f"{len(paradas)} de {total}"
    if paradas:
        parada += f", {_numero(median(paradas), '.1f')} s"
    return (
        f"| {dados['opcao']} | {dados['tipo']} | R$ {_numero(custo, '.3f')} | "
        f"{_numero(espera, '.1f')} s | {acerto} | {parada} | "
        f"{dados.get('nota') or '-'} | {dados.get('erro') or ''} |"
    )


def tabela(pasta: Path = SAIDAS) -> str:
    """A medição mais recente de cada opção e tipo."""
    recentes: dict[tuple[str, str], dict] = {}
    for arquivo in sorted(pasta.glob("*.json"), key=lambda a: a.stat().st_mtime):
        dados = json.loads(arquivo.read_text(encoding="utf-8"))
        recentes[dados["opcao"], dados["tipo"]] = dados
    cabecalho = (
        "| Opção | Áudio | Custo/min | Espera (mediana) | Fim da fala | "
        "Interrupção | Português (1 a 5) | Erro |\n|---|---|---|---|---|---|---|---|"
    )
    return "\n".join([cabecalho, *(linha(d) for d in recentes.values())])
