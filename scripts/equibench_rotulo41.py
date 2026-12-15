"""Fecha a classificação "rótulo sem diferença observável" dos pares com rótulo not_equivalent e veredito equivalent.

O miter do MAFEC compara os VALORES das globais (o que o Csmith resume no checksum) e encerra com platform_main_end(0, 0):
o modo verboso (print_hash_value, ligado por argv[1]=="1") não faz parte do observável dele. Por isso o teste de "argumento 1"
feito pelo miter não prova nada sobre a saída impressa. Este script roda os programas ORIGINAIS do EquiBench (com o runtime
real do Csmith, que imprime) sem argumento e com o argumento "1", e compara stdout e código de saída.

Classes (por par; a pior de todas as comparações vence):
  C0 programas idênticos (tokens)            -> o rótulo não tem como estar certo
  C1 saída igual sem argumento e com "1"     -> rótulo sem diferença observável (confirmado nos dois modos)
  C2 saída igual sem argumento, diferente
     com "1" (modo verboso)                  -> equivalentes na execução padrão; diferem só quando o argumento liga a impressão
  C3 saída diferente SEM argumento           -> o MAFEC teria uma FALSA EQUIVALÊNCIA (investigar com prioridade)
  CX não deu para decidir (compilação, tempo, sinal)
Uso: python equibench_rotulo41.py DCE_0000.parquet --csv lote400_mafec_final.csv --rt csmith_rt/runtime --gen csmith_gen
"""
from __future__ import annotations

import argparse
import csv
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import equibench_tokdiff as T  # noqa: E402

MODOS = {"sem_arg": [], "arg1": ["1"]}


def compila(src: str, inc: list[str], d: Path, nome: str, cc: str, opt: str) -> tuple[Path | None, str]:
    f = d / f"{nome}.c"
    f.write_text(src, encoding="utf-8")
    exe = d / f"{nome}_{cc}{opt}"
    r = subprocess.run([cc, "-w", opt, *inc, str(f), "-o", str(exe), "-lm"], capture_output=True, text=True)
    return (exe, "") if r.returncode == 0 else (None, r.stderr[:200])


def roda(exe: Path, args: list[str], timeout: int) -> tuple[str, str]:
    """(estado, saída): estado = 'rc=N' ou 'timeout'; saída = stdout (o checksum e, no modo verboso, as globais)."""
    try:
        p = subprocess.run([str(exe), *args], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return "timeout", ""
    return f"rc={p.returncode}", p.stdout


def classifica(ident: bool, res: dict[str, tuple[str, str, str, str]]) -> str:
    """res[modo] = (estado_A, saida_A, estado_B, saida_B)."""
    if ident:
        return "C0"
    for m in MODOS:
        ea, oa, eb, ob = res[m]
        if "timeout" in (ea, eb) or ea == "sem_exe" or eb == "sem_exe":
            return "CX"
    ea, oa, eb, ob = res["sem_arg"]
    if (ea, oa) != (eb, ob):
        return "C3"
    ea, oa, eb, ob = res["arg1"]
    return "C1" if (ea, oa) == (eb, ob) else "C2"


def analisa_par(p1: str, p2: str, inc: list[str], cc: str, opt: str, timeout: int) -> dict:
    d = Path(tempfile.mkdtemp(prefix="r41_"))
    try:
        ident = T.toks(p1) == T.toks(p2)
        ea, erra = compila(p1, inc, d, "A", cc, opt)
        eb, errb = compila(p2, inc, d, "B", cc, opt)
        res, difs = {}, []
        for m, args in MODOS.items():
            if ea is None or eb is None:
                res[m] = ("sem_exe", "", "sem_exe", "")
                continue
            sa, oa = roda(ea, args, timeout)
            sb, ob = roda(eb, args, timeout)
            res[m] = (sa, oa, sb, ob)
            if (sa, oa) != (sb, ob):
                la, lb = oa.splitlines(), ob.splitlines()
                difs.append("%s: %d linhas em A, %d em B%s" % (m, len(la), len(lb), "" if oa.splitlines()[-1:] == ob.splitlines()[-1:] else "; última linha difere"))
        return {"classe": classifica(ident, res), "tokens_iguais": int(ident), "detalhe": " | ".join(difs) or (erra or errb)[:160],
                "estado_A": res["sem_arg"][0], "estado_B": res["sem_arg"][2],
                "checksum_A": next((l for l in res["sem_arg"][1].splitlines() if "checksum" in l), ""),
                "checksum_B": next((l for l in res["sem_arg"][3].splitlines() if "checksum" in l), "")}
    finally:
        shutil.rmtree(d, ignore_errors=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("dados", type=Path)
    ap.add_argument("--csv", type=Path, required=True, help="CSV do lote (colunas pair, rotulo, veredito)")
    ap.add_argument("--rt", default="csmith_rt/runtime")
    ap.add_argument("--gen", default="csmith_gen")
    ap.add_argument("--cc", default="gcc", help="compilador: gcc ou clang")
    ap.add_argument("--opt", default="-O0")
    ap.add_argument("--timeout", type=int, default=60)
    ap.add_argument("--pairs", default="")
    ap.add_argument("--saida", type=Path, default=Path("rotulo41_classes.csv"))
    a = ap.parse_args()
    import pyarrow.parquet as pq
    rows = {r["pair_id"]: r for r in pq.read_table(a.dados).to_pylist()}
    if a.pairs:
        ids = [int(x) for x in a.pairs.split(",")]
    else:
        with a.csv.open(encoding="utf-8") as fh:
            ids = sorted(int(r["pair"]) for r in csv.DictReader(fh) if r["rotulo"] == "not_equivalent" and r["veredito"] == "equivalent")
    inc = [f"-I{Path(a.rt).resolve()}", f"-I{Path(a.gen).resolve()}"]
    out = []
    for pid in ids:
        r = rows[pid]
        res = analisa_par(r["program_1_code"], r["program_2_code"], inc, a.cc, a.opt, a.timeout)
        out.append({"pair": pid, **res})
        print(f"par {pid:>3}: {res['classe']}  {res['detalhe']}", flush=True)
    campos = ["pair", "classe", "tokens_iguais", "estado_A", "estado_B", "checksum_A", "checksum_B", "detalhe"]
    with a.saida.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=campos)
        w.writeheader()
        w.writerows(out)
    c = Counter(o["classe"] for o in out)
    print("\n%d pares; compilador %s %s" % (len(out), a.cc, a.opt))
    for k, v in sorted(c.items()):
        print("  %s: %d  %s" % (k, v, [o["pair"] for o in out if o["classe"] == k][:30]))
    print("saída:", a.saida)


if __name__ == "__main__":
    main()
