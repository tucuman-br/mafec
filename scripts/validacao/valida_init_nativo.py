#!/usr/bin/env python3
"""valida_init_nativo.py - confirma por execucao nativa (gcc -O0 -m64) a obrigacao INIT das phi.

O harness INIT e deterministico: nondet_* so sao declaradas, nunca chamadas, e o harness termina em
assert(phi); assume(0). Na execucao nativa, "ASSUME_FALSO" impresso significa que a asserção foi avaliada
e valeu, e so depois o assume(0) terminador foi alcancado. "ASSERCAO_FALHOU" significa que a phi nao vale no estado inicial.
Entrada: valida/phi/*_<modelo>_t*_init_sea.c.i (--modelo, padrao claude; gerados por valida_phi.py).
Saida: valida/init_nativo.csv (init_nativo_<modelo>.csv se o modelo nao for claude).
Somente leitura dos arquivos do MAFEC; nao importa o MAFEC."""
import argparse, collections, csv, glob, os, subprocess, sys, tempfile, time

CMP = os.environ.get("CMP", os.path.expanduser("~/caicsc/compara"))
VAL = CMP + "/valida"
PHI = VAL + "/phi"
OUT = VAL + "/init_nativo.csv"
PRELUDE = """
extern long write(int, const void *, unsigned long);
extern void exit(int);
extern void abort(void);
void __VERIFIER_assume(int c) { if (!c) { write(2, "ASSUME_FALSO\\n", 13); exit(0); } }
void __VERIFIER_error(void) { write(2, "ASSERCAO_FALHOU\\n", 16); abort(); }
"""


def roda(arq, tmo):
    tag = os.path.basename(arq)[: -len("_init_sea.c.i")]
    d = tempfile.mkdtemp(prefix="initnat_")
    src, exe = d + "/h.c", d + "/h"
    with open(arq, errors="replace") as f:
        corpo = f.read()
    with open(src, "w") as f:
        f.write(corpo + PRELUDE)
    c = subprocess.run(["gcc", "-O0", "-m64", "-w", src, "-o", exe], capture_output=True, text=True)
    if c.returncode != 0:
        return tag, "ERRO_COMPILA"
    try:
        p = subprocess.run([exe], capture_output=True, text=True, timeout=tmo)
    except subprocess.TimeoutExpired:
        return tag, "TIMEOUT"
    o = p.stdout + p.stderr
    if "ASSERCAO_FALHOU" in o:
        return tag, "INIT_FALHA"
    if "ASSUME_FALSO" in o:
        return tag, "INIT_VALE"
    return tag, "SEM_CHEGAR"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--timeout", type=int, default=20)
    ap.add_argument("--modelo", default="claude")
    a = ap.parse_args()
    saida = OUT if a.modelo == "claude" else OUT.replace(".csv", "_%s.csv" % a.modelo)
    arqs = sorted(glob.glob(PHI + "/*_%s_t*_init_sea.c.i" % a.modelo))
    print("harness INIT encontrados: %d" % len(arqs))
    cont = collections.Counter()
    with open(saida, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["tag", "resultado", "tempo_s"])
        for arq in arqs:
            t0 = time.time()
            tag, res = roda(arq, a.timeout)
            w.writerow([tag, res, "%.1f" % (time.time() - t0)])
            cont[res] += 1
            print("%-18s %s" % (tag, res))
    print("\nRESUMO:", dict(cont))
    sys.exit(0 if set(cont) <= {"INIT_VALE"} else 1)


if __name__ == "__main__":
    main()
