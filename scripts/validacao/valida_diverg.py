#!/usr/bin/env python3
"""Validação externa dos not_equivalent por divergência: CPAchecker (terminação) em A e em B.
Script separado: não importa nada do MAFEC."""
import argparse, csv, os, re, shutil, signal, subprocess, time
import pyarrow.parquet as pq

BASE = os.environ.get("MAFEC_WORKSPACE", os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")))
PARQ = f"{BASE}/equibench/DCE_0000.parquet"
INC = [f"-I{BASE}/equibench/csmith_rt/runtime", f"-I{BASE}/equibench/csmith_gen"]
OUT = f"{BASE}/compara/valida"
PRP = "CHECK( init(main()), LTL(F end) )\n"
FLOATN = {"_Float128": "long double", "_Float64x": "long double", "_Float32x": "double",
          "_Float64": "double", "_Float32": "float", "_Float16": "float"}
RX = re.compile(r"\b(" + "|".join(FLOATN) + r")\b")

def preprocessa(fonte, destino):
    p = subprocess.run(["gcc", "-E", "-P", *INC, fonte, "-o", destino + ".tmp"],
                       capture_output=True, text=True)
    if p.returncode != 0:
        return p.stderr[-300:]
    txt = open(destino + ".tmp").read()
    open(destino, "w").write(RX.sub(lambda m: FLOATN[m.group(1)], txt))
    os.remove(destino + ".tmp")
    return None

def roda(arq, timeout, heap, cwd):
    t0 = time.time()
    cmd = [shutil.which("cpachecker"), "--svcomp26", "--64", "--spec", f"{OUT}/term.prp",
           "--heap", heap, "--timelimit", f"{timeout}s", "--no-output-files", arq]
    p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, start_new_session=True)
    try:
        out, _ = p.communicate(timeout=timeout * 2 + 60)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        out, _ = p.communicate()
        return "TIMEOUT", time.time() - t0, out
    m = re.search(r"Verification result: (TRUE|FALSE|UNKNOWN)[^\n]*", out)
    if not m:
        return "SEM_RESULTADO", time.time() - t0, out
    res = m.group(1)
    if res == "FALSE":
        res = "FALSE(TERM)" if "termination" in m.group(0) else "FALSE(OUTRA)"
    elif res == "UNKNOWN" and re.search(r"time limit .* elapsed", out):
        res = "TIMEOUT"
    return res, time.time() - t0, out

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pares", nargs="+", type=int)
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--heap", default="2000M")
    a = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)
    open(f"{OUT}/term.prp", "w").write(PRP)
    linhas = {r["pair_id"]: r for r in pq.read_table(PARQ).to_pylist()}
    novo = not os.path.exists(f"{OUT}/valida_diverg.csv")
    saida = open(f"{OUT}/valida_diverg.csv", "a", newline="")
    w = csv.writer(saida)
    if novo:
        w.writerow(["pair", "res_A", "t_A_s", "res_B", "t_B_s", "conclusao"])
    for par in a.pares:
        d = f"{OUT}/pair_{par}"
        os.makedirs(d, exist_ok=True)
        res = {}
        for lado, col in (("A", "program_1_code"), ("B", "program_2_code")):
            fonte = f"{d}/{lado}.c"
            alvo = f"{d}/{lado}.i"
            open(fonte, "w").write(linhas[par][col])
            erro = preprocessa(fonte, alvo)
            if erro:
                res[lado] = ("ERRO_PREPROC", 0.0)
                open(f"{d}/{lado}.log", "w").write(erro)
            else:
                r, t, out = roda(alvo, a.timeout, a.heap, d)
                open(f"{d}/{lado}.log", "w").write(out)
                res[lado] = (r, t)
            print(f"pair {par} {lado}: {res[lado][0]} ({res[lado][1]:.1f} s)", flush=True)
        ra, rb = res["A"][0], res["B"][0]
        if {ra, rb} == {"FALSE(TERM)", "TRUE"}:
            con = "CONFIRMADO: um lado nao termina e o outro termina"
        elif "FALSE(TERM)" in (ra, rb) and ra != rb:
            con = "PARCIAL: nao terminacao provada em um lado; o outro sem prova"
        elif ra == rb == "FALSE(TERM)":
            con = "DIVERGEM_AMBOS: os dois nao terminam (contradiz o veredito)"
        else:
            con = "NAO CONFIRMADO"
        print(f"pair {par}: {con}", flush=True)
        w.writerow([par, ra, f"{res['A'][1]:.1f}", rb, f"{res['B'][1]:.1f}", con])
        saida.flush()

main()
