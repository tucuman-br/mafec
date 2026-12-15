"""Junta as rodadas da comparação num CSV final (mesmas colunas de equibench_compara.COLUNAS).

Base = primeira rodada (400 pares, miter com memcmp byte a byte). Para os pares refeitos com a comparação por valor de
ponteiro (rodada r2) as linhas novas substituem as da base: pares da `parte1` (ambas as ferramentas na r2), e os demais
pares refeitos: CPAchecker da rodada --cpa e UAutomizer da rodada --uaut. Se um par refeito não tiver a ferramenta na
rodada nova, mantém o resultado da base e conta como 'da v1'."""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from equibench_compara import COLUNAS  # noqa: E402

TOOL = {"cpachecker": ("cpachecker", "cpachecker_s", "cpachecker_obs"), "uautomizer": ("uautomizer", "uautomizer_s", "uautomizer_obs")}


def le(p: Path | None) -> dict[int, dict]:
    if not p or not p.exists():
        return {}
    return {int(r["pair"]): r for r in csv.DictReader(p.open(encoding="utf-8"))}


def junta(base: dict, partes: list[dict], cpa: list[dict], uaut: list[dict]) -> tuple[list[dict], dict]:
    out = {p: dict(r) for p, r in base.items()}
    cont = {"parte1": 0, "cpa_r2": 0, "uaut_r2": 0, "cpa_v1": 0, "uaut_v1": 0}
    refeitos: set[int] = set()
    for d in partes:
        for p, r in d.items():
            out[p] = dict(r)
            refeitos.add(p)
            cont["parte1"] += 1
    for nome, fontes, chave in (("cpachecker", cpa, "cpa"), ("uautomizer", uaut, "uaut")):
        for d in fontes:
            for p, r in d.items():
                if p in refeitos and any(p in x for x in partes):
                    continue
                refeitos.add(p)
                if r.get(nome):
                    for c in TOOL[nome]:
                        out[p][c] = r.get(c, "")
                    for c in ("nativo", "ptrg", "sanidade", "gera_erro"):
                        out[p][c] = r.get(c, out[p].get(c, ""))
                    cont[f"{chave}_r2"] += 1
    for p in refeitos:
        if not any(p in x for x in partes):
            if not any(p in x and x[p].get("cpachecker") for x in cpa):
                cont["cpa_v1"] += 1
            if not any(p in x and x[p].get("uautomizer") for x in uaut):
                cont["uaut_v1"] += 1
    return [out[p] for p in sorted(out)], cont


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base", type=Path, required=True)
    ap.add_argument("--parte1", type=Path, nargs="*", default=[])
    ap.add_argument("--cpa", type=Path, nargs="*", default=[])
    ap.add_argument("--uaut", type=Path, nargs="*", default=[])
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    rows, cont = junta(le(a.base), [le(p) for p in a.parte1], [le(p) for p in a.cpa], [le(p) for p in a.uaut])
    with a.out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUNAS, extrasaction="ignore", restval="")
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} pares em {a.out} | {cont}")


if __name__ == "__main__":
    main()
