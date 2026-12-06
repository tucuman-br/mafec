"""Diferença SEMÂNTICA aproximada entre os dois programas de um par do EquiBench: compara a sequência de tokens
(sem comentários nem espaços), então reformatação (clang-format) não aparece. Mostra cada trecho que muda, com contexto
e a última função vista antes dele.
Uso: python equibench_tokdiff.py DCE_0000.parquet --pairs 1,11,7 [--ctx 14] [--max 12]
"""
from __future__ import annotations

import argparse
import difflib
import re
from pathlib import Path

COM = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)
TOK = re.compile(r'"(?:\\.|[^"\\])*"|[A-Za-z_]\w*|\d[\w.]*|<<=|>>=|->|\+\+|--|&&|\|\||<=|>=|==|!=|<<|>>|[-+*/%&|^]=|\S')
FUN = re.compile(r"func_\d+")


def toks(src: str) -> list[str]:
    return TOK.findall(COM.sub(" ", src))


def func_antes(t: list[str], i: int) -> str:
    for j in range(min(i, len(t) - 1), 0, -1):
        if FUN.fullmatch(t[j]) and t[j + 1:j + 2] == ["("] and t[j - 1] not in ("=", "(", ",", "&", "!"):
            return t[j]
    return "(fora de função)"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dados", type=Path)
    ap.add_argument("--pairs", required=True)
    ap.add_argument("--ctx", type=int, default=14)
    ap.add_argument("--max", type=int, default=12)
    a = ap.parse_args()
    import pyarrow.parquet as pq
    rows = {r["pair_id"]: r for r in pq.read_table(a.dados).to_pylist()}
    for pid in [int(x) for x in a.pairs.split(",")]:
        r = rows[pid]
        ta, tb = toks(r["program_1_code"]), toks(r["program_2_code"])
        sm = difflib.SequenceMatcher(None, ta, tb, autojunk=False)
        ops = [o for o in sm.get_opcodes() if o[0] != "equal"]
        print(f"\n########## par {pid}  rótulo={'equivalent' if r['truth_label'] else 'not_equivalent'}  "
              f"tokens A={len(ta)} B={len(tb)}  trechos diferentes={len(ops)}")
        for tag, i1, i2, j1, j2 in ops[: a.max]:
            c = a.ctx
            print(f"\n-- {tag}  (função em A: {func_antes(ta, i1)})")
            print("   A:", " ".join(ta[max(0, i1 - c): i1]), "[[", " ".join(ta[i1:i2])[:400], "]]", " ".join(ta[i2: i2 + c]))
            print("   B:", " ".join(tb[max(0, j1 - c): j1]), "[[", " ".join(tb[j1:j2])[:400], "]]", " ".join(tb[j2: j2 + c]))
        if len(ops) > a.max:
            print(f"\n... mais {len(ops) - a.max} trechos (use --max)")


if __name__ == "__main__":
    main()
