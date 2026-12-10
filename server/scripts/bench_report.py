"""Relatório do benchmark (item 2.7, PARTE 4): junta os CSVs do PC e do Kaggle.

Uso (da raiz do repo ou de `server/`):
    python -m server.scripts.bench_report results-pc.csv results-kaggle.csv > report.md

Uma linha por (combinação, máquina). As linhas de aquecimento (`warmup`) e as
com `error` ficam fora das médias; os erros são contados numa coluna.
"""
from __future__ import annotations

import csv
import statistics
import sys
from collections import defaultdict
from pathlib import Path

TIMES = ["stt_s", "first_token_s", "first_audio_s", "total_s"]
_TIME_LABELS = {"stt_s": "STT", "first_token_s": "1º token", "first_audio_s": "1º áudio",
                "total_s": "total"}


def median(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


def p90(values: list[float]) -> float | None:
    """Percentil 90 com interpolação linear (o mesmo do `numpy.percentile`)."""
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=10, method="inclusive")[8]


def read_rows(paths: list[Path]) -> list[dict]:
    rows: list[dict] = []
    for path in paths:
        with open(path, newline="", encoding="utf-8") as f:
            rows.extend(csv.DictReader(f))
    return rows


def _float(value: str | None) -> float | None:
    return float(value) if value not in (None, "") else None


def summarize(rows: list[dict]) -> list[dict]:
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in rows:
        groups[(row["combo"], row["machine"])].append(row)

    table = []
    for (combo, machine), items in sorted(groups.items()):
        ok = [r for r in items if r["warmup"] != "True" and not r["error"]]
        wers = [w for w in (_float(r["wer"]) for r in ok) if w is not None]
        vrams = [v for v in (_float(r.get("vram_peak_mib")) for r in items) if v is not None]
        summary = {
            "combo": combo,
            "machine": machine,
            "gpu": next((r["gpu"] for r in items if r["gpu"]), ""),
            "n": len(ok),
            "wer_mean": statistics.fmean(wers) if wers else None,
            "vram_peak_mib": int(max(vrams)) if vrams else None,
            "errors": sum(1 for r in items if r["error"]),
        }
        for col in TIMES:
            values = [v for v in (_float(r[col]) for r in ok) if v is not None]
            summary[f"{col}_median"] = median(values)
            summary[f"{col}_p90"] = p90(values)
        table.append(summary)
    return table


def _fmt(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def render(table: list[dict]) -> str:
    head = ["Combinação", "Máquina", "GPU", "n", "WER médio"]
    for col in TIMES:
        head += [f"{_TIME_LABELS[col]} med (s)", f"{_TIME_LABELS[col]} p90 (s)"]
    head += ["VRAM pico (MiB)", "erros"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for s in table:
        cells = [s["combo"], s["machine"], s["gpu"] or "—", str(s["n"]), _fmt(s["wer_mean"], 3)]
        for col in TIMES:
            cells += [_fmt(s[f"{col}_median"]), _fmt(s[f"{col}_p90"])]
        vram = s["vram_peak_mib"]
        cells += ["—" if vram is None else str(vram), str(s["errors"])]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    paths = [Path(p) for p in (sys.argv[1:] if argv is None else argv)]
    if not paths:
        print("uso: python -m server.scripts.bench_report results-pc.csv [results-kaggle.csv ...]",
              file=sys.stderr)
        return 2
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdout.write(render(summarize(read_rows(paths))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
