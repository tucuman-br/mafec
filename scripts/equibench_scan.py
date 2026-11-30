"""Varre a categoria DCE (C) do EquiBench com o C1 do MAFEC e conta os motivos de rejeição.

Entrada: DCE/train/0000.parquet (pyarrow) ou um .json/.jsonl com as linhas (colunas do dataset:
pair_id, program_1_code, program_2_code, truth_label, ...). Cada programa é analisado como programa inteiro
(função alvo `main`, sem parâmetros), exatamente como o C1 o veria. Nada é verificado nem executado além do
`clang -fsyntax-only`. Saída: tabela no terminal e JSON em --out.
Uso: python scripts/equibench_scan.py caminho/0000.parquet --out var/equibench_dce_c1.json
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from collections import Counter
from pathlib import Path

from mafec.auditor.c1_structure import analyze_source
from mafec.config import load_config
from mafec.types import FuncSpec


def load_rows(path: Path) -> list[dict]:
    if path.suffix == ".parquet":
        try:
            import pyarrow.parquet as pq
        except ImportError:
            sys.exit("pyarrow ausente. Instale com: pip install pyarrow (ou use --jsonl com as linhas em JSON)")
        return pq.read_table(path).to_pylist()
    txt = path.read_text(encoding="utf-8")
    if path.suffix == ".jsonl":
        return [json.loads(x) for x in txt.splitlines() if x.strip()]
    d = json.loads(txt)
    return d if isinstance(d, list) else d.get("rows", [])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dados", type=Path)
    ap.add_argument("--out", type=Path, default=Path("var/equibench_dce_c1.json"))
    ap.add_argument("--limite", type=int, default=0, help="só os N primeiros pares (teste rápido)")
    ap.add_argument("--sem-sandbox", action="store_true", help="só para teste sem bwrap; no uso real deixe ligado")
    a = ap.parse_args()
    cfg = load_config()
    if a.sem_sandbox:
        cfg.sandbox_mode = "off"
    spec = FuncSpec(name="main", ret="int", params=(), domain=())
    rows = load_rows(a.dados)
    if a.limite:
        rows = rows[:a.limite]
    tmp = Path(tempfile.mkdtemp(prefix="eqb_c1_"))
    per_code: Counter = Counter()
    per_code_pairs: Counter = Counter()
    per_pair, accepted, n_label = [], 0, Counter()
    try:
        for r in rows:
            pid = r.get("pair_id")
            label = "equivalent" if r.get("truth_label") else "not_equivalent"
            n_label[label] += 1
            codes_pair, rec = set(), {"pair_id": pid, "label": label, "programas": {}}
            for tag, key in (("1", "program_1_code"), ("2", "program_2_code")):
                rep = analyze_source(r[key], f"{pid}_{tag}.c", spec, cfg, tmp / f"{pid}_{tag}")
                rej = [f for f in rep.findings if f.level == "reject"]
                codes = sorted({f.code for f in rej})
                rec["programas"][tag] = {"aceito": rep.ok and not rej, "codigos": codes,
                                         "exemplos": [f"{f.code}: {f.msg[:90]}" for f in rej[:3]]}
                for c in codes:
                    per_code[c] += 1
                codes_pair.update(codes)
            for c in codes_pair:
                per_code_pairs[c] += 1
            ok = all(p["aceito"] for p in rec["programas"].values())
            accepted += ok
            rec["aceito"] = ok
            per_pair.append(rec)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    n = len(rows)
    print(f"pares: {n}  (equivalentes {n_label['equivalent']}, não equivalentes {n_label['not_equivalent']})")
    print(f"aceitos pelo C1: {accepted}/{n}")
    print("\nmotivos de rejeição (pares com ao menos um programa afetado):")
    for c, k in per_code_pairs.most_common():
        print(f"  {c:<18}{k:>5} pares  ({per_code[c]} programas)")
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps({"pares": n, "aceitos": accepted, "por_codigo_pares": per_code_pairs,
                                 "por_codigo_programas": per_code, "detalhe": per_pair},
                                ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\ndetalhe gravado em {a.out}")


if __name__ == "__main__":
    main()
