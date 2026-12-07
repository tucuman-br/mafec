"""Aplica anotações manuais (só para ENFRAQUECER vereditos) sobre o CSV de um lote, sem alterar o original.

Uso: python equibench_anota.py lote400.csv --anotacoes anotacoes_eqb.csv --saida lote400_final.csv
anotacoes_eqb.csv: colunas pair,veredito,classe,motivo   (veredito só pode ser inconclusive ou not_proven)
Regra de segurança: uma anotação nunca promove um par a equivalent/not_equivalent; só rebaixa para inconclusive/not_proven.
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

PERMITIDOS = ("inconclusive", "not_proven")


def aplicar(linhas: list[dict], anot: list[dict]) -> list[dict]:
    por_par = {}
    for a in anot:
        v = a["veredito"].strip()
        if v not in PERMITIDOS:
            raise ValueError(f"par {a['pair']}: anotação '{v}' não permitida (só {PERMITIDOS}); anotação nunca promove um veredito")
        if a["pair"] in por_par:
            raise ValueError(f"par {a['pair']}: anotação duplicada")
        por_par[a["pair"]] = a
    vistos = set()
    out = []
    for r in linhas:
        r = dict(r)
        r["veredito_original"] = r["veredito"]
        r["anotado"] = "0"
        a = por_par.get(str(r["pair"]))
        if a:
            vistos.add(str(r["pair"]))
            r["veredito"] = a["veredito"].strip()
            r["classe"] = a.get("classe", "").strip()
            r["motivo"] = f"[anotado] {a['motivo'].strip()} (original: {r['veredito_original']}: {r['motivo']})"
            r["anotado"] = "1"
        out.append(r)
    faltando = set(por_par) - vistos
    if faltando:
        raise ValueError(f"pares anotados que não existem no CSV: {sorted(faltando)}")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("csv_in", type=Path)
    ap.add_argument("--anotacoes", type=Path, required=True)
    ap.add_argument("--saida", type=Path, required=True)
    a = ap.parse_args()
    linhas = list(csv.DictReader(a.csv_in.open(encoding="utf-8")))
    anot = list(csv.DictReader(a.anotacoes.open(encoding="utf-8")))
    try:
        out = aplicar(linhas, anot)
    except ValueError as e:
        sys.exit(f"erro: {e}")
    campos = list(out[0].keys())
    with a.saida.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=campos)
        w.writeheader()
        w.writerows(out)
    n = sum(r["anotado"] == "1" for r in out)
    print(f"{a.saida}: {len(out)} pares, {n} anotado(s); original intacto: {a.csv_in}")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import equibench_batch as B
    for r in out:
        r["pair"] = int(r["pair"])
        r["tokens_iguais"] = int(r["tokens_iguais"])
    B.resumo(sorted(out, key=lambda r: r["pair"]))


if __name__ == "__main__":
    main()
