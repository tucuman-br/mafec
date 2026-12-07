"""Rodada em lote do miter de programa inteiro (EquiBench/DCE) com a política de vereditos do MAFEC.

Por par: (1) execução NATIVA do miter (clang), (2) ESBMC com Z3 e, opcionalmente, (3) ESBMC com Bitwuzla.
Vereditos (mesma política do auditor):
  equivalent A      ESBMC prova nos dois solvers, e a execução nativa concorda
  equivalent B      ESBMC prova em um solver só (o outro ausente ou sem resposta)
  not_equivalent A  ESBMC acha diferença E a execução nativa a reproduz
  inconclusive      evidências em conflito (SAT x UNSAT, ESBMC x nativo) ou miter que não compila
  not_proven        silêncio do verificador (timeout, erro da ferramenta)
Saídas: CSV por par e resumo (contagens, matriz contra o rótulo, lista de conflitos e de rótulos sem diferença observável).
Uso: python equibench_batch.py DCE_0000.parquet --rt csmith_rt/runtime --gen csmith_gen --workdir lote --csv lote.csv -j 4
"""
from __future__ import annotations

import argparse
import csv
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import equibench_miter as M          # noqa: E402
import equibench_tokdiff as T        # noqa: E402

BASE_FLAGS = "--no-bounds-check --no-pointer-check --no-div-by-zero-check"
CAMPOS = ["pair", "rotulo", "nativo", "esbmc_z3", "esbmc_bw", "tempo_s", "tokens_iguais", "veredito", "classe", "motivo"]


def veredito(nat: str, z3: str, bw: str | None) -> tuple[str, str, str]:
    """(veredito, classe, motivo). nat: igual|DIFERENTE|ERRO|timeout; z3/bw: SUCCESSFUL|FAILED|timeout|ERRO|None."""
    if nat == "ERRO":
        return "inconclusive", "", "o miter não compila (fora do escopo)"
    silenciosos = ("timeout", "ERRO", "UNWIND", None)
    if z3 in silenciosos and bw in silenciosos:
        if "UNWIND" in (z3, bw):
            return "not_proven", "", "limite de desenrolamento: só a asserção de desenrolamento falhou"
        return "not_proven", "", f"sem resposta do verificador (z3={z3}, bitwuzla={bw})"
    res = [r for r in (z3, bw) if r not in silenciosos]
    if "FAILED" in res and "SUCCESSFUL" in res:
        return "inconclusive", "", "z3 e bitwuzla discordam (SAT x UNSAT)"
    if "FAILED" in res:
        if nat == "DIFERENTE":
            return "not_equivalent", "A", "diferença do ESBMC reproduzida pela execução nativa"
        return "inconclusive", "", f"SAT do ESBMC não reproduzido pela execução nativa ({nat})"
    # só SUCCESSFUL
    if nat == "DIFERENTE":
        return "inconclusive", "", "ESBMC prova equivalência, mas a execução nativa diverge"
    if nat == "timeout":
        return "inconclusive", "", "execução nativa sem resposta; prova do ESBMC não confirmada"
    return ("equivalent", "A", "ESBMC prova nos dois solvers; nativo igual") if len(res) == 2 else \
           ("equivalent", "B", "ESBMC prova em um solver; nativo igual")


FALHA = re.compile(r"FAILED\s+\[[^\]]+\]\s+line\s+\d+\s+(\S+)")     # o ESBMC alinha o nº da linha com espaços variáveis


def falhas_do_log(out: str) -> list[str]:
    return FALHA.findall(out)


def esbmc(f: Path, inc: list[str], solver: str, unwind: int, timeout: int, log: Path | None = None) -> tuple[str, list[str]]:
    """(resultado, asserções que falharam). O log completo é gravado quando o resultado não é SUCCESSFUL."""
    if not shutil.which("esbmc"):
        return "ERRO", []
    try:
        cp = subprocess.run(["esbmc", "-D__EQB_VERIF__", *inc, *BASE_FLAGS.split(), solver, str(f), "--unwind", str(unwind),
                             "--timeout", f"{timeout}s"], capture_output=True, text=True, timeout=timeout + 30)
    except subprocess.TimeoutExpired:
        return "timeout", []
    out = cp.stdout + cp.stderr
    falhas = falhas_do_log(out)
    if "VERIFICATION SUCCESSFUL" in out:
        return "SUCCESSFUL", []
    if log is not None:
        log.write_text(out, encoding="utf-8")
    if "VERIFICATION FAILED" in out:
        if falhas and all(x == "unwinding" for x in falhas):
            return "UNWIND", falhas                        # só o limite --unwind foi excedido; não há contraexemplo de valores
        return "FAILED", falhas
    return ("timeout" if ("Timed out" in out or "timeout" in out.lower()) else "ERRO"), []


def um_par(r: dict, a: argparse.Namespace) -> dict:
    pid = r["pair_id"]
    inc = [f"-I{a.rt}", f"-I{a.gen}"]
    t0 = time.time()
    lab = "equivalent" if r["truth_label"] else "not_equivalent"
    p1, p2 = r["program_1_code"], r["program_2_code"]
    tok_eq = T.toks(p1) == T.toks(p2)
    nat, ptrg = "ERRO", set()
    try:
        src, _, _ = M.build(p1, p2)
        f = a.workdir / f"miter_{pid}.c"
        f.write_text(src, encoding="utf-8")
        cp = subprocess.run(["clang", "-w", a.opt_nat, *inc, "-o", str(f.with_suffix("")), str(f), "-lm"], capture_output=True, text=True)
        if cp.returncode == 0:
            try:
                rp = subprocess.run([str(f.with_suffix(""))], capture_output=True, text=True, timeout=a.timeout_nat)
                ptrg = {x.split()[1] for x in rp.stdout.splitlines() if x.startswith("PTRG")}
                nat = "igual" if "MITER igual" in rp.stdout else "DIFERENTE"
            except subprocess.TimeoutExpired:
                nat = "timeout"
    except Exception as e:                                  # miter não construído
        nat = "ERRO"
        print(f"par {pid}: {e}", file=sys.stderr)
    z3 = bw = None
    unw = a.unwind
    falhas: list[str] = []
    if nat != "ERRO" and not a.so_nativo:
        try:
            src, _, _ = M.build(p1, p2, skip=ptrg, checks="todos", inc=inc, campo=True, virgula=True)
            f = a.workdir / f"miter_{pid}_esbmc.c"
            f.write_text(src, encoding="utf-8")
            for unw in [a.unwind] + [u for u in (2000, 8000) if u > a.unwind]:      # escalona só se a única falha for o desenrolamento
                z3, falhas = esbmc(f, inc, "--z3", unw, a.timeout, a.workdir / f"esbmc_{pid}_z3.log")
                if z3 != "UNWIND":
                    break
            if a.segundo and z3 in ("SUCCESSFUL", "FAILED"):
                bw, _ = esbmc(f, inc, "--bitwuzla", unw, a.timeout, a.workdir / f"esbmc_{pid}_bw.log")
        except Exception as e:
            z3 = "ERRO"
            print(f"par {pid}: {e}", file=sys.stderr)
    v, c, m = veredito(nat, z3, bw)
    if a.so_nativo:
        v, c, m = "so_nativo", "", "somente execução nativa (ESBMC não executado)"
    if unw != a.unwind:
        m += f" [unwind {unw}]"
    if falhas and v == "inconclusive":
        m += f" [asserções: {', '.join(dict.fromkeys(falhas))[:80]}]"
    return {"pair": pid, "rotulo": lab, "nativo": nat, "esbmc_z3": z3 or "-", "esbmc_bw": bw or "-",
            "tempo_s": f"{time.time() - t0:.1f}", "tokens_iguais": int(tok_eq), "veredito": v, "classe": c, "motivo": m}


def resumo(rows: list[dict]) -> None:
    from collections import Counter
    n = len(rows)
    print(f"\n==== resumo: {n} pares ====")
    cv = Counter((r["veredito"] + (" " + r["classe"] if r["classe"] else "")) for r in rows)
    for k, v in sorted(cv.items()):
        print(f"  {k:<20}{v:>5}")
    print("\n  matriz (linhas = rótulo, colunas = veredito):")
    cols = ["equivalent", "not_equivalent", "inconclusive", "not_proven"]
    print(f"  {'':<16}" + "".join(f"{c:>16}" for c in cols))
    for lab in ("equivalent", "not_equivalent"):
        print(f"  {lab:<16}" + "".join(f"{sum(1 for r in rows if r['rotulo'] == lab and r['veredito'] == c):>16}" for c in cols))
    fe = [r for r in rows if r["rotulo"] == "not_equivalent" and r["veredito"] == "equivalent"]
    fd = [r for r in rows if r["rotulo"] == "equivalent" and r["veredito"] == "not_equivalent"]
    print(f"\n  veredito 'equivalent' contra rótulo 'not_equivalent': {len(fe)}  (todos com execução nativa igual)")
    print(f"     dos quais com os dois programas idênticos em tokens: {sum(r['tokens_iguais'] for r in fe)}  pares: {[r['pair'] for r in fe][:40]}")
    print(f"  veredito 'not_equivalent' contra rótulo 'equivalent' (falsa diferença): {len(fd)}  pares: {[r['pair'] for r in fd][:40]}")
    inc = [r for r in rows if r["veredito"] in ("inconclusive", "not_proven")]
    print(f"\n  inconclusive/not_proven: {len(inc)}")
    for mot, k in Counter(r["motivo"] for r in inc).most_common(8):
        print(f"     {k:>4}  {mot}")
    ts = sorted(float(r["tempo_s"]) for r in rows)
    if ts:
        print(f"\n  tempo por par: mediana {ts[len(ts)//2]:.1f}s, máximo {ts[-1]:.1f}s, total {sum(ts):.0f}s (soma dos pares)")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dados", type=Path)
    ap.add_argument("--rt", default="csmith_rt/runtime")
    ap.add_argument("--gen", default="csmith_gen")
    ap.add_argument("--workdir", type=Path, default=Path("lote"))
    ap.add_argument("--csv", type=Path, default=Path("lote.csv"))
    ap.add_argument("--faixa", default="", help="ex.: 0:50 (índices de pair_id); vazio = todos")
    ap.add_argument("--pairs", default="", help="lista de pair_id separados por vírgula (tem prioridade sobre --faixa)")
    ap.add_argument("--unwind", type=int, default=500)
    ap.add_argument("--timeout", type=int, default=300, help="timeout do ESBMC (s)")
    ap.add_argument("--timeout-nat", dest="timeout_nat", type=int, default=30, help="timeout da execução nativa do miter (s)")
    ap.add_argument("--opt-nat", dest="opt_nat", default="-O0", help="nível de otimização do clang na execução nativa")
    ap.add_argument("--so-nativo", dest="so_nativo", action="store_true", help="só a execução nativa, sem ESBMC (triagem rápida)")
    ap.add_argument("--sem-segundo", dest="segundo", action="store_false", help="não roda o Bitwuzla (tudo que provar fica classe B)")
    ap.add_argument("-j", type=int, default=4, help="pares em paralelo")
    ap.add_argument("--retomar", action="store_true", help="pula pares que já estão no CSV")
    a = ap.parse_args()
    import pyarrow.parquet as pq
    rows = {r["pair_id"]: r for r in pq.read_table(a.dados).to_pylist()}
    ids = sorted(rows)
    if a.pairs:
        ids = [int(x) for x in a.pairs.split(",")]
    elif a.faixa:
        lo, hi = (int(x) for x in a.faixa.split(":"))
        ids = [i for i in ids if lo <= i < hi]
    a.workdir.mkdir(parents=True, exist_ok=True)
    feitos: list[dict] = []
    if a.retomar and a.csv.exists():
        feitos = [{**r, "pair": int(r["pair"]), "tokens_iguais": int(r["tokens_iguais"])} for r in csv.DictReader(a.csv.open(encoding="utf-8"))]
        ids = [i for i in ids if i not in {r["pair"] for r in feitos}]
    novo = not a.csv.exists() or not a.retomar
    lock = threading.Lock()
    fh = a.csv.open("w" if novo else "a", newline="", encoding="utf-8")
    w = csv.DictWriter(fh, fieldnames=CAMPOS)
    if novo:
        w.writeheader()
    out = list(feitos)
    print(f"{len(ids)} pares a rodar com {a.j} em paralelo (já feitos: {len(feitos)})", file=sys.stderr)
    with ThreadPoolExecutor(max_workers=a.j) as ex:
        futs = {ex.submit(um_par, rows[i], a): i for i in ids}
        for k, fu in enumerate(as_completed(futs), 1):
            r = fu.result()
            with lock:
                w.writerow(r)
                fh.flush()
                out.append(r)
            print(f"[{k}/{len(ids)}] par {r['pair']:>3} {r['rotulo']:<15} nativo={r['nativo']:<9} z3={r['esbmc_z3']:<10} bw={r['esbmc_bw']:<10} -> {r['veredito']} {r['classe']}", file=sys.stderr)
    fh.close()
    resumo(sorted(out, key=lambda r: r["pair"]))


if __name__ == "__main__":
    main()
