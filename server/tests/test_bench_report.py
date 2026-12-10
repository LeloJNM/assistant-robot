"""Relatório do benchmark (item 2.7, PARTE 4, T14): junta os CSVs do PC e do Kaggle."""
from __future__ import annotations

import csv

from scripts import bench_local as bl
from scripts import bench_report as br


def _write(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=bl.CSV_COLUMNS)
        w.writeheader()
        for r in rows:
            base = {c: "" for c in bl.CSV_COLUMNS}
            base.update(r)
            w.writerow(base)


def _row(combo, machine, total, *, warmup=False, error="", wer="", vram="3000", sample="01"):
    return {
        "combo": combo, "sample": sample, "machine": machine, "gpu": "GPU",
        "warmup": str(warmup), "transcript": "x", "wer": wer,
        "stt_s": total / 4, "first_token_s": total / 2, "first_audio_s": total * 0.75,
        "total_s": total, "reply_pcm_bytes": 10, "error": error, "vram_peak_mib": vram,
    }


def test_mediana_e_p90():
    assert br.median([1, 2, 3, 10]) == 2.5
    assert br.median([]) is None
    assert br.p90([1, 2, 3, 4, 5, 6, 7, 8, 9, 10]) == 9.1


def test_warmup_e_erro_ficam_fora_mas_erros_sao_contados(tmp_path):
    pc, kg = tmp_path / "pc.csv", tmp_path / "kaggle.csv"
    _write(pc, [
        _row("A0", "pc", 99.0, warmup=True),
        _row("A0", "pc", 1.0, wer="0.0", vram="3100"),
        _row("A0", "pc", 2.0, wer="0.5"),
        _row("A0", "pc", 3.0),
        _row("A0", "pc", 10.0),
        _row("A0", "pc", 50.0, error="Falha na transcrição"),
    ])
    _write(kg, [_row("A0", "kaggle", 0.5, wer="0.1", vram="9000"), _row("K1", "kaggle", 0.7)])

    table = br.summarize(br.read_rows([pc, kg]))
    by_key = {(s["combo"], s["machine"]): s for s in table}

    a0 = by_key[("A0", "pc")]
    assert a0["n"] == 4
    assert a0["errors"] == 1
    assert a0["total_s_median"] == 2.5
    assert a0["wer_mean"] == 0.25
    assert a0["vram_peak_mib"] == 3100
    assert by_key[("A0", "kaggle")]["n"] == 1
    assert [(s["combo"], s["machine"]) for s in table] == [
        ("A0", "kaggle"), ("A0", "pc"), ("K1", "kaggle"),
    ]


def test_render_markdown_tem_uma_linha_por_combo_e_maquina(tmp_path):
    pc = tmp_path / "pc.csv"
    _write(pc, [_row("A0", "pc", 1.0), _row("A2", "pc", 2.0, wer="0.1")])

    md = br.render(br.summarize(br.read_rows([pc])))
    lines = [ln for ln in md.splitlines() if ln.startswith("| A")]

    assert len(lines) == 2
    assert md.splitlines()[0].startswith("| Combinação | Máquina | GPU | n |")
    assert "—" in lines[0]  # sem WER (nenhuma referência) vira travessão
