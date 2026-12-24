#!/usr/bin/env python3
"""Checagem independente de UB: compila A e B com clang -fsanitize=undefined,address e executa.
Complementa valida_saida.py: se um lado tem UB, a diferença observada pode ser consequência dele.
Script separado: não importa nada do MAFEC."""
import argparse, csv, os, re, subprocess
from concurrent.futures import ThreadPoolExecutor

BASE = os.environ.get("MAFEC_WORKSPACE", os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")))
PARQ = f"{BASE}/equibench/DCE_0000.parquet"
INC = [f"-I{BASE}/equibench/csmith_rt/runtime", f"-I{BASE}/equibench/csmith_gen"]
OUT = os.environ.get("VAL_OUT", f"{BASE}/compara/valida")
SAN = ["-fsanitize=undefined,address", "-fno-sanitize-recover=all", "-fno-omit-frame-pointer"]

def lado(fonte, binario, otim, timeout, cc="clang"):
    p = subprocess.run([cc, otim, "-g", "-w", *SAN, *INC, fonte, "-o", binario], capture_output=True, text=True)
    if p.returncode != 0:
        return "ERRO_COMPILACAO", p.stderr[-120:].replace("\n", " ")
    try:
        r = subprocess.run([binario], capture_output=True, text=True, timeout=timeout,
                           env={**os.environ, "ASAN_OPTIONS": "detect_leaks=0:abort_on_error=0"})
    except subprocess.TimeoutExpired:
        return "TIMEOUT", f">{timeout}s"
    txt = r.stderr
    m = re.search(r"runtime error: ([^\n]{0,110})", txt)
    if m:
        return "UB", "UBSan: " + m.group(1)
    m = re.search(r"ERROR: AddressSanitizer: ([^\n]{0,90})", txt)
    if m:
        return "UB", "ASan: " + m.group(1)
    if r.returncode != 0:
        return "FALHA", f"rc={r.returncode}"
    return "LIMPO", ""

def um(par, d, otim, timeout, cc="clang"):
    res = {}
    for l in ("A", "B"):
        res[l] = lado(f"{d}/{l}.c", f"{d}/{l}.san", otim, timeout, cc)
    ea, eb = res["A"][0], res["B"][0]
    if ea == eb == "LIMPO":
        con = "LIMPOS"
    elif "TIMEOUT" in (ea, eb):
        con = "TIMEOUT"
    elif ea == "UB" and eb == "UB":
        con = "UB_EM_AMBOS"
    elif ea == "UB":
        con = "UB_SO_EM_A"
    elif eb == "UB":
        con = "UB_SO_EM_B"
    else:
        con = "OUTRO"
    return con, res

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pares", nargs="*", type=int)
    ap.add_argument("--auto", action="store_true")
    ap.add_argument("--otim", default="-O1")
    ap.add_argument("--cc", default="clang")
    ap.add_argument("--timeout", type=int, default=30)
    ap.add_argument("-j", type=int, default=2)
    ap.add_argument("--teste-dir")
    a = ap.parse_args()
    if a.teste_dir:
        print(um(0, a.teste_dir, a.otim, a.timeout, a.cc)); return
    import pyarrow.parquet as pq
    if a.auto:
        pares = [int(r["pair"]) for r in csv.DictReader(open(f"{BASE}/equibench/mafec_llm_oficial_pares.csv"))
                 if r["veredito"] == "not_equivalent" and r["nativo"] == "DIFERENTE"]
    else:
        pares = a.pares
    linhas = {r["pair_id"]: r for r in pq.read_table(PARQ).to_pylist()}
    caminho = f"{OUT}/valida_ub.csv"
    feitos = {int(r["pair"]) for r in csv.DictReader(open(caminho))} if os.path.exists(caminho) else set()
    fh = open(caminho, "a", newline=""); w = csv.writer(fh)
    if not feitos:
        w.writerow(["pair", "A", "A_detalhe", "B", "B_detalhe", "conclusao"])
    todo = [p for p in pares if p not in feitos]
    print(f"{len(todo)} pares a processar; {a.otim}; -j {a.j}", flush=True)

    def tarefa(par):
        d = f"{OUT}/pair_{par}"; os.makedirs(d, exist_ok=True)
        open(f"{d}/A.c", "w").write(linhas[par]["program_1_code"])
        open(f"{d}/B.c", "w").write(linhas[par]["program_2_code"])
        con, res = um(par, d, a.otim, a.timeout, a.cc)
        return par, res, con

    with ThreadPoolExecutor(max_workers=max(1, a.j)) as ex:
        for par, res, con in ex.map(tarefa, todo):
            w.writerow([par, res["A"][0], res["A"][1], res["B"][0], res["B"][1], con]); fh.flush()
            print(f"par {par:>3} A={res['A'][0]:<6} B={res['B'][0]:<6} {con}", flush=True)

if __name__ == "__main__":
    main()
