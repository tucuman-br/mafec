"""Censo por texto dos programas C do EquiBench (DCE): quantos têm cada construto fora do escopo do MAFEC.

Não compila nada (o dataset depende do `csmith.h`, que não acompanha os dados). Remove comentários e conta
construtos por expressão regular; os números são APROXIMADOS (heurística de texto, não AST) e servem para
dimensionar a extensão necessária. Uso: python scripts/equibench_census.py DCE_0000.parquet --out var/equibench_censo.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

from mafec.auditor.c1_structure import strip_comments

FEATURES = {
    "include_csmith":      (r'#\s*include\s*"csmith\.h"', "usa o runtime do Csmith (csmith.h)"),
    "include_sistema":     (r'#\s*include\s*<', "inclui cabeçalho de sistema"),
    "pragma_ou_define":    (r'^\s*#\s*(pragma|define|if|ifdef|ifndef|undef)\b', "pragma/define/#if"),
    "macros_safe_math":    (r'\bsafe_\w+_func\w*\s*\(', "macros/funções safe_math do Csmith"),
    "volatile":            (r'\bvolatile\b', "volatile"),
    "static":              (r'\bstatic\b', "static"),
    "global_com_ou_sem_init": (r'^(?:static\s+|extern\s+|const\s+|volatile\s+|unsigned\s+|signed\s+|struct\s+\w+\s+|union\s+\w+\s+)*[A-Za-z_]\w*(?:\s*\*+\s*|\s+)[A-Za-z_]\w*\s*(?:\[[^\]]*\]\s*)*(?:=[^;(]*)?;', "variável global (aprox.)"),
    "struct_ou_union":     (r'\b(struct|union)\s+\w*\s*\{', "definição de struct/union"),
    "campo_de_bits":       (r':\s*\d+\s*;', "campo de bits"),
    "ponteiro":            (r'\*\s*[A-Za-z_(]|\w\s*\*\s*\w', "ponteiro (aprox.)"),
    "array":               (r'\w\s*\[[^\]]*\]', "array"),
    "tipo_64_bits":        (r'\b(u?int64_t|long\s+long|uint64_t)\b', "tipo de 64 bits"),
    "goto":                (r'\bgoto\b', "goto"),
    "switch":              (r'\bswitch\b', "switch"),
    "laco_for_while":      (r'\b(for|while)\s*\(', "laço for/while"),
    "printf_ou_io":        (r'\b(printf|puts|putchar|fprintf|platform_main_\w+)\s*\(', "E/S ou runtime"),
    "main_sem_parametros": (r'\bint\s+main\s*\(\s*(void)?\s*\)', "main sem parâmetros"),
}


RAW = {"include_csmith", "include_sistema", "pragma_ou_define"}


def load_rows(path: Path):
    if path.suffix == ".parquet":
        try:
            import pyarrow.parquet as pq
        except ImportError:
            sys.exit("pyarrow ausente (pip install pyarrow)")
        return pq.read_table(path).to_pylist()
    txt = path.read_text(encoding="utf-8")
    return [json.loads(x) for x in txt.splitlines() if x.strip()] if path.suffix == ".jsonl" else json.loads(txt)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dados", type=Path)
    ap.add_argument("--out", type=Path, default=Path("var/equibench_censo.json"))
    a = ap.parse_args()
    rows = load_rows(a.dados)
    comp = {k: re.compile(rx, re.M) for k, (rx, _) in FEATURES.items()}
    prog = Counter()
    n_prog = 0
    sizes, nfun = [], []
    for r in rows:
        for key in ("program_1_code", "program_2_code"):
            raw = r[key]
            code = strip_comments(raw)[0]      # sem comentários nem conteúdo de strings
            n_prog += 1
            sizes.append(len(code.splitlines()))
            for k, rx in comp.items():
                if rx.search(raw if k in RAW else code):      # diretivas: texto original (strip apaga "csmith.h")
                    prog[k] += 1
            nfun.append(len(re.findall(r'^[A-Za-z_][\w\s\*]*\w\s*\([^;{]*\)\s*\{', code, re.M)))
    sizes.sort()
    print(f"programas analisados: {n_prog} ({len(rows)} pares)")
    print(f"linhas: mediana {sizes[len(sizes)//2]}, mín {sizes[0]}, máx {sizes[-1]}; funções por programa (aprox.): média {sum(nfun)/len(nfun):.1f}")
    print(f"\n{'construto':<26}{'programas':>10}{'%':>7}")
    for k, (_, desc) in FEATURES.items():
        print(f"{desc:<42}{prog[k]:>6}{100*prog[k]/n_prog:>7.1f}")
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps({"programas": n_prog, "pares": len(rows), "contagem": prog,
                                 "linhas_mediana": sizes[len(sizes)//2]}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\ngravado em {a.out}")


if __name__ == "__main__":
    main()
