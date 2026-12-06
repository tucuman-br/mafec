"""Auditoria de alcançabilidade da mutação: os trechos em que os dois programas de um par diferem (por tokens) chegam a executar?

Para cada par: compara os tokens de A e B (sem comentários nem formatação), mede a cobertura de linhas de cada programa com
gcc --coverage (gcov) e diz, por trecho diferente, se alguma linha dele executou. Se NENHUM trecho executa, a mutação está em
código morto e a equivalência observável é esperada. Se algum executa e os observáveis do miter são iguais, o par é marcado
para revisão: ou o efeito é mascarado, ou é um ponto cego do miter.
Uso: python equibench_dead.py DCE_0000.parquet --csv lote400.csv --rt csmith_rt/runtime --gen csmith_gen
     python equibench_dead.py DCE_0000.parquet --pairs 1,11,17 --rt ... --gen ...
"""
from __future__ import annotations

import argparse
import bisect
import csv
import difflib
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

COM = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)
TOK = re.compile(r'"(?:\\.|[^"\\])*"|[A-Za-z_]\w*|\d[\w.]*|<<=|>>=|->|\+\+|--|&&|\|\||<=|>=|==|!=|<<|>>|[-+*/%&|^]=|\S')
GCOV = re.compile(r"^\s*([^:]+):\s*(\d+):")


def toks_pos(src: str) -> list[tuple[str, int]]:
    """(token, nº da linha) preservando as linhas originais (comentários viram quebras de linha equivalentes)."""
    limpo = COM.sub(lambda m: "\n" * m.group(0).count("\n"), src)
    quebras = [i for i, c in enumerate(limpo) if c == "\n"]
    return [(m.group(0), bisect.bisect_left(quebras, m.start()) + 1) for m in TOK.finditer(limpo)]


def cobertura(src: str, inc: list[str]) -> dict[int, int | None] | None:
    """linha -> contagem (None = linha sem código). None se não compilou ou não executou."""
    d = Path(tempfile.mkdtemp(prefix="cov_"))
    try:
        (d / "p.c").write_text(src, encoding="utf-8")
        cp = subprocess.run(["gcc", "-w", "-O0", "--coverage", *inc, "-o", str(d / "p"), str(d / "p.c"), "-lm"],
                            capture_output=True, text=True, cwd=d)
        if cp.returncode:
            return None
        try:
            subprocess.run([str(d / "p")], capture_output=True, text=True, timeout=60, cwd=d)
        except subprocess.TimeoutExpired:
            return None
        gd = sorted(d.glob("*.gcda"))
        if not gd:
            return None
        subprocess.run(["gcov", *[g.name for g in gd]], capture_output=True, text=True, cwd=d)
        arq = d / "p.c.gcov"
        if not arq.exists():
            return None
        cob: dict[int, int | None] = {}
        for ln in arq.read_text(errors="replace").splitlines():
            m = GCOV.match(ln)
            if not m:
                continue
            c, n = m.group(1).strip().rstrip("*"), int(m.group(2))
            if n == 0:
                continue
            cob[n] = int(c) if c.isdigit() else (0 if c in ("#####", "=====") else None)
        return cob
    finally:
        shutil.rmtree(d, ignore_errors=True)


def executou(cob: dict[int, int | None], linhas: list[int]) -> bool:
    """Alguma linha do trecho executou? Linha sem código herda a contagem da anterior que tenha (instrução em várias linhas)."""
    for ln in linhas:
        k = ln
        while k > 0 and cob.get(k) is None and ln - k < 15:
            k -= 1
        if (cob.get(k) or 0) > 0:
            return True
    return False


def analisar(a: str, b: str, inc: list[str]) -> dict:
    pa, pb = toks_pos(a), toks_pos(b)
    ta, tb = [t for t, _ in pa], [t for t, _ in pb]
    ops = [o for o in difflib.SequenceMatcher(None, ta, tb, autojunk=False).get_opcodes() if o[0] != "equal"]
    if not ops:
        return {"estado": "idênticos", "trechos": 0, "exec": 0, "detalhe": []}
    ca, cb = cobertura(a, inc), cobertura(b, inc)
    if ca is None or cb is None:
        return {"estado": "sem cobertura (não compilou/executou)", "trechos": len(ops), "exec": -1, "detalhe": []}
    det, n_exec = [], 0
    for tag, i1, i2, j1, j2 in ops:
        la = sorted({ln for _, ln in pa[i1:i2]})
        lb = sorted({ln for _, ln in pb[j1:j2]})
        ea = executou(ca, la) if la else False
        eb = executou(cb, lb) if lb else False
        if ea or eb:
            n_exec += 1
        det.append({"tag": tag, "A": " ".join(ta[i1:i2])[:160], "B": " ".join(tb[j1:j2])[:160], "exec_A": ea, "exec_B": eb})
    return {"estado": "mutação em código nunca executado" if n_exec == 0 else f"{n_exec} trecho(s) executado(s)",
            "trechos": len(ops), "exec": n_exec, "detalhe": det}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dados", type=Path)
    ap.add_argument("--csv", type=Path, help="CSV do lote: audita os pares com rótulo not_equivalent e veredito equivalent")
    ap.add_argument("--pairs", default="")
    ap.add_argument("--rt", default="csmith_rt/runtime")
    ap.add_argument("--gen", default="csmith_gen")
    ap.add_argument("--saida", type=Path, default=Path("auditoria_mutacao.csv"))
    a = ap.parse_args()
    import pyarrow.parquet as pq
    rows = {r["pair_id"]: r for r in pq.read_table(a.dados).to_pylist()}
    if a.pairs:
        ids = [int(x) for x in a.pairs.split(",")]
    else:
        ids = sorted(int(r["pair"]) for r in csv.DictReader(a.csv.open(encoding="utf-8"))
                     if r["rotulo"] == "not_equivalent" and r["veredito"] == "equivalent")
    inc = [f"-I{Path(a.rt).resolve()}", f"-I{Path(a.gen).resolve()}"]
    out = []
    for pid in ids:
        r = rows[pid]
        res = analisar(r["program_1_code"], r["program_2_code"], inc)
        out.append({"pair": pid, "estado": res["estado"], "trechos": res["trechos"], "executados": res["exec"]})
        print(f"par {pid:>3}: {res['estado']}  (trechos diferentes: {res['trechos']})")
        for d in res["detalhe"]:
            if d["exec_A"] or d["exec_B"]:
                print(f"     EXECUTADO ({'A' if d['exec_A'] else ''}{'B' if d['exec_B'] else ''}) {d['tag']}: A=[{d['A']}] B=[{d['B']}]")
    with a.saida.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["pair", "estado", "trechos", "executados"])
        w.writeheader()
        w.writerows(out)
    from collections import Counter
    print("\nresumo:", dict(Counter(o["estado"].split(" (")[0] if o["executados"] <= 0 else "com trechos executados" for o in out)))


if __name__ == "__main__":
    main()
